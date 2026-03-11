#!/usr/bin/env python3
"""
Extract word-level glyph templates from a Tibia game frame.

Runs char-level OCR with position tracking on each line, then crops the
exact pixel region for each target phrase and saves it as a PNG in
font_template/words/.  Updates font_template/words.json with metadata.

Usage:
    python build_word_glyphs.py <frame_image> [--overwrite]
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from ocr_template import (
    GLYPH_HEIGHT, MATCH_THRESHOLD, MIN_SPACE_GAP,
    binarize_white, detect_lines, load_bg_template,
    prepare_glyphs, remove_background,
)

# ---------------------------------------------------------------------------
# Phrases to extract
# ---------------------------------------------------------------------------

# Simple phrases: found anywhere in the frame.
TARGET_PHRASES = [
    "loses",
    "hitpoints",
    "due to an",
    "due to your",
    "attack",
    "attack by",
    "critical",
    "charm",
]

# Grouped phrases: the anchor (full phrase) is found first, then each member
# word is extracted from that SAME line/occurrence to guarantee clean crops.
GROUPED_PHRASES: dict[str, list[str]] = {
    "Bounty Talisman Effect: More Damage Dealt": [
        "Bounty",
        "Talisman",
        "Effect:",
        "More",
        "Damage",
        "Dealt",
    ],
}

WORDS_DIR = Path("font_template/words")
WORDS_META = Path("font_template/words.json")


# ---------------------------------------------------------------------------
# OCR with position tracking
# ---------------------------------------------------------------------------
def ocr_line_positions(
    bw_line: np.ndarray,
    glyphs: list[tuple[str, np.ndarray]],
) -> tuple[str, list[tuple[str, int, int]]]:
    """
    Like ocr_line but also returns per-character positions.

    Returns:
        text    — recognised string (spaces included)
        tokens  — list of (char, x_start, x_end) for every character AND
                  space token (' ', gap_start, gap_end)
    """
    line_h, line_w = bw_line.shape
    if line_h < GLYPH_HEIGHT:
        return "", []

    line_f = bw_line.astype(np.float32) / 255.0

    candidates: list[tuple[int, int, str, float]] = []
    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gw > line_w or gh > line_h:
            continue
        result = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)
        for x in np.where(result[0] >= MATCH_THRESHOLD)[0]:
            candidates.append((int(x), gw, char, float(result[0, x])))

    if not candidates:
        return "", []

    candidates.sort(key=lambda c: (c[0], -c[3]))

    by_x: dict[int, list] = defaultdict(list)
    for x, gw, char, score in candidates:
        by_x[x].append((gw, char, score))

    best_at_x = {
        x: max(opts, key=lambda o: (round(o[2] / 0.05) * 0.05, o[0]))
        for x, opts in by_x.items()
    }

    selected: list[tuple[int, int, str]] = []
    occupied_until = -1
    for x in sorted(best_at_x):
        if x < occupied_until:
            continue
        gw, char, _ = best_at_x[x]
        selected.append((x, gw, char))
        occupied_until = x + gw

    # Build token list — include explicit space tokens so phrase matching works
    tokens: list[tuple[str, int, int]] = []
    for i, (x, gw, char) in enumerate(selected):
        if i > 0:
            prev_end = selected[i - 1][0] + selected[i - 1][1]
            if x - prev_end >= MIN_SPACE_GAP:
                tokens.append((" ", prev_end, x))
        tokens.append((char, x, x + gw))

    text = "".join(t[0] for t in tokens)
    return text, tokens


# ---------------------------------------------------------------------------
# Phrase lookup
# ---------------------------------------------------------------------------
def find_phrase_bounds(
    tokens: list[tuple[str, int, int]],
    phrase: str,
) -> tuple[int, int] | None:
    """Return (x_start, x_end) of the first occurrence of phrase in tokens.

    Handles multi-character tokens (ligatures like 'rt', 'tt') by building an
    explicit mapping from text-string position → token index.
    """
    # Build text string and a parallel list mapping each char position → token index
    text_chars: list[str] = []
    char_to_token: list[int] = []
    for i, (ch, _, _) in enumerate(tokens):
        for c in ch:  # ligature 'tt' contributes two chars, both pointing to token i
            text_chars.append(c)
            char_to_token.append(i)

    text = "".join(text_chars)
    idx = text.find(phrase)
    if idx == -1:
        return None

    tok_start = char_to_token[idx]
    tok_end   = char_to_token[idx + len(phrase) - 1]
    return tokens[tok_start][1], tokens[tok_end][2]


def phrase_to_filename(phrase: str) -> str:
    name = (
        phrase.replace(" ", "_")
              .replace(":", "colon")
              .replace("(", "open")
              .replace(")", "close")
              .replace("'", "")
              .replace(".", "dot")
    )
    # Avoid leading dots (hidden files on Unix)
    name = name.lstrip("_")
    return name + ".png"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Extract word-level glyph templates")
    parser.add_argument("frame", help="Path to a frame image")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing entries in words.json",
    )
    parser.add_argument(
        "--phrases",
        nargs="+",
        metavar="PHRASE",
        help="Only extract these specific phrases (overrides existing entries)",
    )
    args = parser.parse_args()

    frame_path = Path(args.frame)
    frame = cv2.imread(str(frame_path))
    if frame is None:
        print(f"Cannot load {frame_path}")
        sys.exit(1)

    WORDS_DIR.mkdir(parents=True, exist_ok=True)

    # Load existing metadata
    if WORDS_META.exists():
        with open(WORDS_META) as f:
            meta: dict = json.load(f)
    else:
        meta = {}

    bg = load_bg_template()
    glyphs = prepare_glyphs()

    frame_clean = remove_background(frame, bg) if bg is not None else frame
    bw = binarize_white(frame_clean)
    lines_y = detect_lines(bw)

    # OCR every line once, keep results for phrase searching
    all_lines: list[tuple[str, list, int]] = []
    for y in lines_y:
        y_end = min(y + GLYPH_HEIGHT, bw.shape[0])
        text, tokens = ocr_line_positions(bw[y:y_end, :], glyphs)
        if text.strip():
            all_lines.append((text, tokens, y))

    print(f"\nFrame: {frame_path.name}  |  {len(all_lines)} text lines detected\n")

    extracted: list[str] = []
    skipped: list[str] = []
    not_found: list[str] = []

    def save_phrase(phrase: str, tokens: list, y: int) -> bool:
        """Crop and save one phrase from the given tokens/line. Returns True on success."""
        bounds = find_phrase_bounds(tokens, phrase)
        if bounds is None:
            return False
        x0, x1 = bounds
        crop = bw[y : y + GLYPH_HEIGHT, x0:x1]
        if crop.size == 0:
            return False
        filename = phrase_to_filename(phrase)
        cv2.imwrite(str(WORDS_DIR / filename), crop)
        meta[phrase] = {
            "file": f"words/{filename}",
            "width": crop.shape[1],
            "height": crop.shape[0],
            "source": frame_path.name,
        }
        print(f"  + {phrase!r:45s}  x=[{x0}:{x1}]  y={y}  ({crop.shape[1]}x{crop.shape[0]}px)")
        extracted.append(phrase)
        return True

    only = set(args.phrases) if args.phrases else None

    def should_extract(phrase: str) -> bool:
        if only is not None:
            return phrase in only
        return phrase not in meta or args.overwrite

    # If --phrases includes entries not in TARGET_PHRASES or GROUPED_PHRASES,
    # search for them as ad-hoc simple phrases.
    known = set(TARGET_PHRASES) | set(GROUPED_PHRASES) | {
        m for members in GROUPED_PHRASES.values() for m in members
    }
    if only:
        for phrase in only - known:
            if not any(save_phrase(phrase, tokens, y) for _, tokens, y in all_lines):
                not_found.append(phrase)

    # Simple phrases: search any line
    for phrase in TARGET_PHRASES:
        if not should_extract(phrase):
            skipped.append(phrase)
            continue
        found = any(save_phrase(phrase, tokens, y) for _, tokens, y in all_lines)
        if not found:
            not_found.append(phrase)

    # Grouped phrases: find anchor line first, extract all members from it
    for anchor, members in GROUPED_PHRASES.items():
        anchor_line = None
        for _, tokens, y in all_lines:
            if find_phrase_bounds(tokens, anchor) is not None:
                anchor_line = (tokens, y)
                break

        if anchor_line is None:
            not_found.extend(
                [p for p in [anchor] + members if should_extract(p)]
            )
            continue

        tokens, y = anchor_line

        # Anchor itself
        if should_extract(anchor):
            if not save_phrase(anchor, tokens, y):
                not_found.append(anchor)
        else:
            skipped.append(anchor)

        # Member words — all from the same anchor line
        for phrase in members:
            if not should_extract(phrase):
                skipped.append(phrase)
                continue
            if not save_phrase(phrase, tokens, y):
                not_found.append(phrase)

    # Save updated metadata
    with open(WORDS_META, "w") as f:
        json.dump(meta, f, indent=2)

    print(f"\nExtracted: {len(extracted)}  |  Skipped (exist): {len(skipped)}  |  Not found: {len(not_found)}")
    if skipped:
        print(f"  skipped : {skipped}  (use --overwrite to replace)")
    if not_found:
        print(f"  missing : {not_found}")
    print(f"\nMetadata saved to {WORDS_META}")


if __name__ == "__main__":
    main()
