import os
import json
import re
from pathlib import Path

from dotenv import load_dotenv

from common.config_loader import get

load_dotenv()

LOCATORS_DIR = Path(__file__).resolve().parent.parent / "locators"


def _locators_file(platform: str) -> Path:
    return LOCATORS_DIR / f"{platform}_locators.txt"


def load_locators(platform: str) -> dict:
    """Load locators from locators/{platform}_locators.txt.

    Returns dict: locator_name -> [expr1, expr2, ...]
    First expression is primary; subsequent same-named entries are fallbacks.
    Lines starting with # are comments.
    """
    locators = {}
    path = _locators_file(platform)
    if not path.exists():
        print(f"[WARNING] Locators file not found: {path}", flush=True)
        return locators

    with path.open("r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            name, expr = line.split("=", 1)
            name = name.strip()
            expr = expr.strip()
            if not name or not expr:
                continue
            locators.setdefault(name, []).append(expr)
    return locators


def _eval_expr(page, expr_str: str):
    """Evaluate a Playwright locator expression safely with page in scope."""
    try:
        return eval(expr_str, {"page": page, "re": re, "__builtins__": {}}, {})
    except Exception as e:
        print(f"[WARNING] Failed to evaluate locator expression: {expr_str!r} -> {e}", flush=True)
        return None


def _has_match(locator) -> bool:
    if locator is None:
        return False
    try:
        return locator.count() > 0
    except Exception:
        return False


def _append_locator_line(platform: str, locator_name: str, suggested: str):
    path = _locators_file(platform)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"\n{locator_name} = {suggested}")


def _suggested_in_txt(platform: str, locator_name: str, suggested: str) -> bool:
    locators = load_locators(platform)
    return suggested in locators.get(locator_name, [])


def apply_auto_correct():
    """Process changed_locators.json at the start of each run.

    If auto_correct_locator is ON:
      - Append each suggested locator to the corresponding locator txt file (as fallback).
      - Remove the entry from changed_locators.json.
    If OFF:
      - If suggested locator is already in the txt file, remove the entry.
      - Otherwise keep the entry for manual handling.
    """
    auto_correct = get("auto_correct_locator", True)

    CHANGED_LOCATORS_FILE = LOCATORS_DIR / "changed_locators.json"
    if not CHANGED_LOCATORS_FILE.exists():
        return

    try:
        with CHANGED_LOCATORS_FILE.open("r", encoding="utf-8") as f:
            entries = json.load(f)
    except Exception:
        return

    if not entries:
        return

    remaining = []

    for entry in entries:
        platform = entry.get("platform")
        locator_name = entry.get("locator_name")
        suggested = entry.get("suggested_locator")

        if not platform or not locator_name or not suggested:
            remaining.append(entry)
            continue

        if auto_correct:
            if not _suggested_in_txt(platform, locator_name, suggested):
                _append_locator_line(platform, locator_name, suggested)
                print(f"[AUTO-CORRECT] Appended suggested locator for {platform}/{locator_name}", flush=True)
        else:
            if _suggested_in_txt(platform, locator_name, suggested):
                print(f"[AUTO-CORRECT] Suggested locator already present for {platform}/{locator_name}, removing entry", flush=True)
            else:
                remaining.append(entry)
                print(f"[AUTO-CORRECT] auto_correct off and suggested not in txt, keeping entry for {platform}/{locator_name}", flush=True)

    CHANGED_LOCATORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with CHANGED_LOCATORS_FILE.open("w", encoding="utf-8") as f:
        json.dump(remaining, f, indent=2, ensure_ascii=False)


def resolve_locator(page, platform: str, locator_name: str, purpose: str):
    """Resolve a locator by trying primary + fallbacks; first match wins.

    No Gemini Vision fallback is used anymore. Broken locators simply fail
    and return None so the caller can decide how to handle it.
    """
    entries = load_locators(platform).get(locator_name, [])
    if not entries:
        print(f"[WARNING] No locator entries found for '{locator_name}' in {platform}_locators.txt", flush=True)
        return None

    # Check each expression immediately; first match wins (no timeout wait)
    for expr_str in entries:
        loc = _eval_expr(page, expr_str)
        if loc is not None and _has_match(loc):
            return loc

    print(f"[WARNING] All {len(entries)} locator(s) failed for '{locator_name}'. No vision fallback available.", flush=True)
    return None
