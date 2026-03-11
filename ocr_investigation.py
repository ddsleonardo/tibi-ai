"""
OCR quality audit for log.json.

Runs match_line() from templates.py on every entry and reports:
  - entries that don't match any known template (likely OCR errors)
  - entries with structural artifacts (double spaces, trailing garbage, etc.)

Usage:
    python ocr_investigation.py [log_json_path]
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from templates import match_line

LOG_PATH = Path("output/2026-03-10 01-26-32/log.json")

# Prefixes that are expected not to match any combat template — not OCR errors
_SYSTEM_PREFIXES = (
    "Channel", "Guild", "Players online", "Vocation",
    "You are ", "You advanced",
)

# Regex heuristics for structural artifacts
_DOUBLE_SPACE = re.compile(r"  ")
_TRAILING_GARBAGE = re.compile(r"[\"'\[\]|\\]$")
_LONE_LETTER = re.compile(r"(?<!\w)(?![aAI])([A-Za-z])(?!\w)")

# Strip leading timestamp (HH:MM or HH:MM:SS) to get the body
_TS_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?\s*")


def body(text: str) -> str:
    return _TS_RE.sub("", text).strip()


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else LOG_PATH
    with open(path) as f:
        entries = json.load(f)

    total = len(entries)
    matched = 0
    system_count = 0
    unmatched: list[str] = []
    artifacts: dict[str, list[str]] = defaultdict(list)

    for entry in entries:
        text = entry["text"]
        b = body(text)

        # Classify
        if any(b.startswith(p) for p in _SYSTEM_PREFIXES):
            system_count += 1
            continue

        result = match_line(text)
        if result is not None:
            matched += 1
        else:
            unmatched.append(text)

        # Artifact checks (on all entries, including matched)
        if _DOUBLE_SPACE.search(b):
            artifacts["double space"].append(text)
        if _TRAILING_GARBAGE.search(b):
            artifacts["trailing garbage char"].append(text)
        # Lone non-trivial letter token (e.g. "loses s hitpoints")
        tokens = b.split()
        for tok in tokens:
            if len(tok) == 1 and tok.isalpha() and tok not in ("a", "A", "I"):
                artifacts["lone letter token"].append(text)
                break

    # --- Report ---
    unmatched_count = len(unmatched)
    print(f"\n{'='*60}")
    print(f"  OCR Quality Report — {path.name}")
    print(f"{'='*60}")
    print(f"  Total entries          : {total:,}")
    print(f"  Matched templates      : {matched:,} ({matched/total*100:.1f}%)")
    print(f"  System / non-template  : {system_count:,}")
    print(f"  Unmatched (potential errors): {unmatched_count:,} ({unmatched_count/total*100:.1f}%)")
    print(f"  Artifact detections    : {sum(len(v) for v in artifacts.values()):,}")

    # Group unmatched by first 4 words of body for readability
    grouped: dict[str, list[str]] = defaultdict(list)
    for text in unmatched:
        key = " ".join(body(text).split()[:4])
        grouped[key].append(text)

    print(f"\n{'─'*60}")
    print(f"  Unmatched entries ({unmatched_count}), grouped by prefix (up to 5 each)")
    print(f"{'─'*60}")
    for key in sorted(grouped, key=lambda k: -len(grouped[k])):
        entries_for_key = grouped[key]
        print(f"\n[{key!r}] ({len(entries_for_key)} entries)")
        for text in entries_for_key[:5]:
            print(f"    {text}")
        if len(entries_for_key) > 5:
            print(f"    ... and {len(entries_for_key) - 5} more")

    print(f"\n{'─'*60}")
    print(f"  Structural artifact detections")
    print(f"{'─'*60}")
    if not artifacts:
        print("  None found.")
    for kind, texts in artifacts.items():
        print(f"\n[{kind}] ({len(texts)} entries)")
        for text in texts[:10]:
            print(f"    {text}")
        if len(texts) > 10:
            print(f"    ... and {len(texts) - 10} more")

    print()


if __name__ == "__main__":
    main()
