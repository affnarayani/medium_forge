import os
import sys
import json
import random
from pathlib import Path

from dotenv import load_dotenv

from google import genai

from common.config_loader import get

load_dotenv()

STATUS_FILE = Path("json/status.json")
ARTICLE_FILE = Path("json/article.json")
TOPICS_FILE = Path("data/topics.txt")
LINKS_FILE = Path("data/links.txt")

GEMINI_MODEL = get("gemini_model", "gemini-3.5-flash-lite")

ARTICLE_TEMPLATE = """IMPORTANT: Your entire response must be wrapped in a single ```json code block.
Do not print any JSON outside of a code block under any circumstances.
Do not add any text, explanation, or markdown before or after the code block.

Write a highly engaging article for Medium on the topic: "{TOPIC}".
Length: 800-1200 words.

CRITICAL PROMOTION REQUIREMENT:
You must include a dedicated, standalone paragraph key exactly named "p_cta" placed at a natural narrative transition point — roughly in the middle of the article.
The paragraph IMMEDIATELY BEFORE "p_cta" must end on a curiosity-triggering note: it should tease a deeper insight, hint at a practical solution, or raise a compelling question that makes the reader feel they need more.
The "p_cta" paragraph itself must feel like a natural continuation of that curiosity — not a commercial break. It should directly echo the specific language or idea from the preceding paragraph, making the connection feel precise and inevitable. Never use generic reassuring phrases like 'you're not alone' or 'many people feel this way' — the bridge must feel sharp and specific, not comforting.
The value of "p_cta" MUST be exactly formatted in this clean structure:
[1-2 sentences bridging from the preceding paragraph's curiosity hook.] Click Here to Read More on This Topic: {PROMO_LINK}

OUTPUT FORMATTING:
You MUST deliver the entire article strictly inside a single JSON code block. No conversational text or markdown outside of it.
The JSON structure must match this layout exactly (the 'p_cta' key position is flexible but must be placed naturally between your content paragraphs):
{
  "title": "{TOPIC}",
  "p1": "Paragraph 1 content...",
  "p2": "Paragraph 2 content...",
  ...
  "p_cta": "[Bridge sentence(s) continuing from the preceding paragraph.] Click Here to Read More on This Topic: {PROMO_LINK}",
  ...
  "pn": "Paragraph n content...",
  "conclusion": "Conclusion content...",
  "keywords": ["keyword1", "keyword2", "keyword3", "keyword4", "keyword5"]
}

REMINDER 1: The 'title' value must match exactly with: "{TOPIC}".
REMINDER 2: The 'keywords' array MUST contain strictly exactly 5 relevant keywords.
REMINDER 3: Place 'p_cta' dynamically where it fits the narrative — not forced after a fixed paragraph number.
REMINDER 4: The paragraph before 'p_cta' must end with a curiosity hook. The 'p_cta' must open with 1-2 bridge sentences that directly echo the specific idea or language of that hook — never use generic filler phrases.
"""


def get_last_topic() -> str:
    print("[STEP] Reading topics.txt...", flush=True)
    if not TOPICS_FILE.exists():
        raise FileNotFoundError("❌ 'topics.txt' file not found.")
    with TOPICS_FILE.open("r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]
    if not lines:
        raise ValueError("❌ 'topics.txt' is empty.")
    selected_topic = lines[-1]
    print(f"[OK] Selected last topic: '{selected_topic}'", flush=True)
    return selected_topic


def remove_last_topic_from_file():
    print("[STEP] Removing the processed topic from topics.txt...", flush=True)
    if not TOPICS_FILE.exists():
        return
    with TOPICS_FILE.open("r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]
    if lines:
        lines.pop()
    with TOPICS_FILE.open("w", encoding="utf-8") as f:
        for line in lines:
            f.write(f"{line}\n")
    print("[OK] Topic successfully removed from topics.txt", flush=True)


def get_random_promo_link() -> str:
    print("[STEP] Reading links.txt...", flush=True)
    if not LINKS_FILE.exists():
        raise FileNotFoundError("❌ 'links.txt' file not found.")
    with LINKS_FILE.open("r", encoding="utf-8") as f:
        links = [line.strip() for line in f if line.strip()]
    if not links:
        raise ValueError("❌ 'links.txt' is empty. No promo link found.")
    selected_link = random.choice(links)
    print(f"[OK] Randomly selected promo link: '{selected_link}'", flush=True)
    return selected_link


def build_article_prompt(topic: str, promo_link: str) -> str:
    return (
        ARTICLE_TEMPLATE
        .replace("{TOPIC}", topic)
        .replace("{PROMO_LINK}", promo_link)
    )


def extract_json(text: str) -> dict:
    if "```json" in text:
        text = text.split("```json", 1)[1]
    if "```" in text:
        text = text.rsplit("```", 1)[0]
    return json.loads(text.strip())


def generate_article(topic: str, promo_link: str) -> dict:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set in environment/.env")

    client = genai.Client(api_key=api_key)
    prompt = build_article_prompt(topic, promo_link)

    print("[STEP] Generating article via Gemini 3.5 flash lite...", flush=True)
    response = client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
    text = (response.text or "").strip()
    if not text:
        raise RuntimeError("❌ Gemini returned empty response.")

    parsed = extract_json(text)
    parsed["title"] = topic
    return parsed


def run():
    print("[START] Script started", flush=True)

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

    if status_data.get("generate_content") is not False or status_data.get("generate_image") is not False:
        print("[INFO] Condition did not match (both not False). Exiting safely...", flush=True)
        sys.exit(0)

    print("[OK] Status check passed. Proceeding...", flush=True)

    # File init/clear at the beginning
    ARTICLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with ARTICLE_FILE.open("w", encoding="utf-8") as f:
        f.write("")
    print("[OK] 'article.json' cleared/initialized", flush=True)

    # Get topic and promo link
    try:
        topic = get_last_topic()
        promo_link = get_random_promo_link()
    except Exception as e:
        print(f"[ERROR] Error reading config files: {e}", flush=True)
        sys.exit(1)

    # Generate article via Gemini 3.5 flash lite
    try:
        article_data = generate_article(topic, promo_link)
    except Exception as e:
        print(f"[ERROR] Article generation failed: {e}", flush=True)
        sys.exit(1)

    print("[STEP] Saving to article.json...", flush=True)
    with ARTICLE_FILE.open("w", encoding="utf-8") as f:
        json.dump(article_data, f, indent=4, ensure_ascii=False)
    print("[OK] Article successfully saved to article.json", flush=True)

    remove_last_topic_from_file()

    # =========================
    # UPDATE STATUS
    # =========================
    print("[STEP] Updating status.json...", flush=True)
    status_data["generate_content"] = True
    status_data["generate_image"] = False
    with STATUS_FILE.open("w", encoding="utf-8") as f:
        json.dump(status_data, f, indent=4, ensure_ascii=False)
    print("[OK] status.json successfully updated (generate_content=True)", flush=True)

    print("[DONE] Script finished", flush=True)


if __name__ == "__main__":
    run()
