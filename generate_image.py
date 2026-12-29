import os
import sys
import json
from pathlib import Path
from urllib.parse import urlencode
import urllib.request
import urllib.error

from dotenv import load_dotenv

from google import genai

from common.config_loader import get

load_dotenv()

STATUS_FILE = Path("json/status.json")
ARTICLE_FILE = Path("json/article.json")
IMAGE_DIR = Path("image")
IMAGE_DIR.mkdir(exist_ok=True)
IMAGE_PATH = IMAGE_DIR / "pin.png"

GEMINI_MODEL = get("gemini_model", "gemini-3.5-flash-lite")
API_URL = "https://bing-works.onrender.com/generate"
MAX_PROMPT_CHARS = 1800
TARGET_PROMPT_CHARS = 1500
MAX_POLICY_RETRIES = 5
MAX_CHAR_REWRITE_ATTEMPTS = 100
REQUEST_TIMEOUT = 180


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def prompt_char_count(prompt: str) -> int:
    """Strict character count for the image generation prompt."""
    return len(prompt)


def detect_aspect(prompt: str) -> str:
    """Guess image orientation/aspect from the generation prompt text."""
    text = prompt.lower()
    if "16:9" in text or "landscape" in text or "wide" in text:
        return "landscape"
    if "9:16" in text or "portrait" in text:
        return "portrait"
    return "square"


def call_image_api(prompt: str, aspect: str, api_key: str):
    params = {"prompt": prompt, "aspect": aspect, "x_api_key": api_key}
    url = API_URL + "?" + urlencode(params)
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        body = resp.read().decode("utf-8")
        return resp.status, body


def download_image(image_url: str, dest: Path) -> bool:
    try:
        with urllib.request.urlopen(image_url, timeout=REQUEST_TIMEOUT) as resp:
            data = resp.read()
        dest.write_bytes(data)
        return True
    except Exception as e:
        print(f"[WARNING] Image download failed: {e}", flush=True)
        return False


def rewrite_prompt_via_gemini(current_prompt: str, failed_prompts: list, char_instruction: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("[WARNING] GEMINI_API_KEY not set. Cannot rewrite prompt.", flush=True)
        return current_prompt

    client = genai.Client(api_key=api_key)

    failed_context = ""
    if failed_prompts:
        failed_context = (
            "\n\nReference — the following prompts were already tried and did NOT work "
            "(policy rejection or other failure). Do NOT repeat them or anything similar:\n"
        )
        for i, fp in enumerate(failed_prompts, 1):
            failed_context += f"{i}. {fp}\n"

    rewrite_prompt = (
        "You are a prompt engineer for Bing Image Generation. "
        "Rewrite the given image-generation prompt so it is compliant with Bing image generation content policy. "
        + char_instruction +
        "\n\nOriginal prompt:\n" + current_prompt + failed_context +
        "\nReturn ONLY the rewritten prompt text, no markdown, no code block, no explanation."
    )

    try:
        response = client.models.generate_content(model=GEMINI_MODEL, contents=rewrite_prompt)
        text = (response.text or "").strip().strip("`").strip()
        if text:
            return text
    except Exception as e:
        print(f"[WARNING] Gemini prompt rewrite failed: {e}", flush=True)
    return current_prompt


def enforce_char_limit(prompt: str, failed_prompts: list) -> str:
    """Keep rewriting via Gemini until the prompt is within 1800 characters (no 5-retry cap here)."""
    attempts = 0
    while prompt_char_count(prompt) > MAX_PROMPT_CHARS and attempts < MAX_CHAR_REWRITE_ATTEMPTS:
        attempts += 1
        print(
            f"[STEP] Prompt exceeds {MAX_PROMPT_CHARS} chars ({prompt_char_count(prompt)}). "
            f"Rewriting via Gemini... (attempt {attempts})",
            flush=True,
        )
        prompt = rewrite_prompt_via_gemini(
            prompt,
            failed_prompts,
            f"Rewrite the prompt to be around {TARGET_PROMPT_CHARS} characters. "
            f"Hard limit: it must never exceed {MAX_PROMPT_CHARS} characters. "
            f"Keep the core visual intent intact.",
        )
    if prompt_char_count(prompt) > MAX_PROMPT_CHARS:
        print(
            f"[WARNING] Prompt still exceeds {MAX_PROMPT_CHARS} chars after {MAX_CHAR_REWRITE_ATTEMPTS} attempts.",
            flush=True,
        )
    return prompt


def run():
    print("[START] Image generation script started", flush=True)

    # =========================
    # STATUS CHECK
    # =========================
    if not STATUS_FILE.exists():
        print("[ERROR] status.json file not found. Exiting...", flush=True)
        sys.exit(0)
    try:
        with STATUS_FILE.open("r", encoding="utf-8") as f:
            status_data = json.load(f)
    except Exception as e:
        print(f"[ERROR] status.json parse failed: {e}. Exiting...", flush=True)
        sys.exit(0)

    # Runs only when generate_content == True and generate_image == False
    if status_data.get("generate_content") is not True or status_data.get("generate_image") is not False:
        print("[INFO] Condition did not match (generate_content True and generate_image False required). Exiting safely...", flush=True)
        sys.exit(0)

    print("[OK] Status check passed. Proceeding to image generation...", flush=True)

    load_env()
    api_key = os.getenv("API_KEY")
    if not api_key:
        print("API_KEY not found in .env")
        return

    print("[STEP] Loading article JSON...", flush=True)
    ARTICLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with ARTICLE_FILE.open("r", encoding="utf-8") as json_file:
        article_data = json.load(json_file)
    article_title = article_data["title"]
    article_keywords = article_data.get("keywords", [])
    print(f"[OK] Article Title extracted: {article_title}", flush=True)

    # Build image generation prompt from article details
    base_prompt = (
        "You are an expert AI image engineer specializing in editorial and article cover visuals. "
        "Based on the following article details, generate a highly descriptive, cinematic, and emotionally resonant image "
        "suitable for a Medium article header image. The image should NOT look like a book cover. "
        "Instead, it should feel like a high-quality editorial photograph or digital artwork — "
        "think conceptual, atmospheric, and thought-provoking, the kind used in top Medium publications. "
        "The scene should metaphorically represent the core theme without showing any text, titles, or book covers. "
        "Vary the visual style intentionally — choose ONE of the following that best fits the article's emotional tone: "
        "surreal illustration, cinematic photography, abstract art, minimalist concept art, or moody atmospheric scene. "
        "Do NOT default to clichéd imagery like figures surrounded by swirling thoughts or cracked heads. "
        "Push toward unexpected, elegant, and original visual metaphors that feel fresh and premium. "
        "Respond ONLY with the final optimized image. Do not include any introduction, explanation, or markdown.\n\n"
        "Article Details:\n"
        f"Title: {article_title}\n"
        f"Core Keywords: {', '.join(article_keywords)}\n"
        "STRICT RULES: No text, no words, no letters, no book covers, no logos anywhere in the image. "
        "Suitable as a Medium article hero image."
    )

    aspect = detect_aspect(base_prompt)
    print(f"[OK] Detected image aspect/orientation from prompt: {aspect}", flush=True)

    current_prompt = base_prompt
    failed_prompts = []

    # Enforce character limit first (unlimited retries until under 1800)
    current_prompt = enforce_char_limit(current_prompt, failed_prompts)

    success = False
    api_response = None

    for attempt in range(1, MAX_POLICY_RETRIES + 1):
        print(f"[STEP] Calling image generation API... Attempt {attempt}/{MAX_POLICY_RETRIES}", flush=True)
        try:
            status, body = call_image_api(current_prompt, aspect, api_key)
        except urllib.error.HTTPError as e:
            status = e.code
            body = e.read().decode("utf-8", errors="replace")
            print(f"[API] HTTP {status}: {body}", flush=True)
        except urllib.error.URLError as e:
            print(f"[API] URL error: {e}", flush=True)
            break
        except Exception as e:
            print(f"[API] Unexpected error: {e}", flush=True)
            break

        if status == 200:
            print(f"[OK] Image generation succeeded: {body}", flush=True)
            api_response = body
            success = True
            break

        if status == 400 and ("content policy" in body.lower() or "policy" in body.lower()):
            print(f"[WARNING] Prompt rejected by content policy. Rewriting via Gemini 3.5 flash lite...", flush=True)
            failed_prompts.append(current_prompt)
            current_prompt = rewrite_prompt_via_gemini(
                current_prompt,
                failed_prompts,
                f"Rewrite the prompt to be compliant with Bing image generation content policy. "
                f"Target length: around {TARGET_PROMPT_CHARS} characters. "
                f"Hard limit: never exceed {MAX_PROMPT_CHARS} characters.",
            )
            current_prompt = enforce_char_limit(current_prompt, failed_prompts)
            continue

        print(f"[ERROR] Image generation API returned status {status}. Body: {body}", flush=True)
        break

    if not success:
        print("❌ Image generation failed after retries. Exiting program.", flush=True)
        sys.exit(1)

    # Parse response and download the first image
    try:
        resp_data = json.loads(api_response)
    except Exception as e:
        print(f"[ERROR] Failed to parse image API response: {e}", flush=True)
        sys.exit(1)

    images = resp_data.get("images", [])
    if not images:
        print("[ERROR] No images returned in API response.", flush=True)
        sys.exit(1)

    first_url = images[0]["url"]
    print(f"[STEP] Downloading generated image: {first_url}", flush=True)
    if not download_image(first_url, IMAGE_PATH):
        print("❌ Failed to download generated image. Exiting program.", flush=True)
        sys.exit(1)
    print(f"✅ Image downloaded successfully: {IMAGE_PATH}", flush=True)

    # Update status to both True
    status_data["generate_content"] = True
    status_data["generate_image"] = True
    with STATUS_FILE.open("w", encoding="utf-8") as f:
        json.dump(status_data, f, indent=4, ensure_ascii=False)

    print("[DONE] Image generation successfully processed.", flush=True)


if __name__ == "__main__":
    run()
