"""
One-time script: extract spell glyph templates from server log crops.

Analogous to extract_word_glyphs.py but writes to font_template/spells/
and updates font_template/spells.json instead of words.json.

Spell text appears as yellow within log lines like:
    "21:16:26 Ashiok Planeswalker [423]: adori gran mort"

White binarization detects lines (timestamps are white); colored binarization
extracts the actual yellow glyph pixels.

Usage:
    python extract_spell_glyphs.py output/spell_glyphs/_crops/
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from ocr_template import (
    GLYPH_HEIGHT, MATCH_THRESHOLD, MIN_SPACE_GAP,
    binarize_colored, binarize_white, detect_lines, load_bg_template,
    prepare_glyphs, remove_background,
)

# Individual spell component words to extract
WANTED_WORDS: set[str] = {
    "adori",
    "vita",
    "utamo",
    "exana",
    "med",
    "ico",
    "exeta",
    "res",
    "amp",
    "kor",
    "moe",
    "tempo",
    "utito",
    "pox",
}

# Full spell phrases to extract
WANTED_SPELLS: set[str] = {
    "adori gran mort",
    # healing / utility
    "exura gran",
    "exura vita",
    "exura max vita",
    "exura med ico",
    "utamo vita",
    "exana vita",
    "exana pox",
    "exeta res",
    "utani tempo hur",
    "utito tempo",
    # damage
    "exori gran",
    "exori mas",
    "exori kor",
    "exori amp kor",
    "exori moe",
}

WANTED = WANTED_WORDS | WANTED_SPELLS

SPELLS_META_PATH = Path("font_template/spells.json")
SPELLS_DIR = Path("font_template/spells")


def tokenize_line(line_bw: np.ndarray, glyphs: list) -> list[tuple[int, int, str]]:
    """Return resolved token list [(x, width, text), ...] for a binarized line."""
    line_h, line_w = line_bw.shape
    if line_h < GLYPH_HEIGHT:
        return []

    line_f = line_bw.astype(np.float32) / 255.0
    candidates = []
    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gw > line_w or gh > line_h:
            continue
        result = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)
        row = result[0]
        for x in np.where(row >= MATCH_THRESHOLD)[0]:
            candidates.append((int(x), gw, char, float(row[x])))

    if not candidates:
        return []

    candidates.sort(key=lambda c: (c[0], -c[3]))
    by_x: dict[int, list] = defaultdict(list)
    for x, gw, char, score in candidates:
        by_x[x].append((gw, char, score))
    best_at_x = {
        x: max(opts, key=lambda o: (round(o[2] / 0.05) * 0.05, o[0]))
        for x, opts in by_x.items()
    }

    tokens: list[tuple[int, int, str]] = []
    occupied_until = -1
    for x in sorted(best_at_x.keys()):
        if x < occupied_until:
            continue
        gw, char, _ = best_at_x[x]
        tokens.append((x, gw, char))
        occupied_until = x + gw

    return tokens


def tokens_to_words(tokens: list[tuple[int, int, str]]) -> list[tuple[str, int, int]]:
    """Group tokens into words by space gaps. Returns [(word, x_start, x_end), ...]."""
    if not tokens:
        return []
    groups: list[list[tuple[int, int, str]]] = []
    current: list[tuple[int, int, str]] = [tokens[0]]
    for i in range(1, len(tokens)):
        gap = tokens[i][0] - (tokens[i - 1][0] + tokens[i - 1][1])
        if gap >= MIN_SPACE_GAP:
            groups.append(current)
            current = []
        current.append(tokens[i])
    groups.append(current)

    result = []
    for group in groups:
        word = "".join(c for _, _, c in group)
        x_start = group[0][0]
        x_end = group[-1][0] + group[-1][1]
        result.append((word, x_start, x_end))
    return result


def main(crops_dir: Path):
    glyphs = prepare_glyphs()
    bg = load_bg_template()

    spells_meta = json.loads(SPELLS_META_PATH.read_text()) if SPELLS_META_PATH.exists() else {}

    already_have = set(spells_meta.keys())
    wanted = WANTED - already_have
    if not wanted:
        print("All spell glyphs already in spells.json.")
        return

    print(f"Looking for: {sorted(wanted)}")

    found: dict[str, tuple[np.ndarray, str]] = {}  # phrase -> (pixels, source)

    for crop_file in sorted(crops_dir.glob("*.png")):
        if not wanted - set(found.keys()):
            break

        crop = cv2.imread(str(crop_file))
        if crop is None:
            continue

        cleaned = remove_background(crop, bg)
        bw_white = binarize_white(cleaned)
        lines_y = detect_lines(bw_white)

        bw_color = binarize_colored(crop)

        for y in lines_y:
            y_end = min(y + GLYPH_HEIGHT, bw_white.shape[0])

            line_white = bw_white[y:y_end, :]
            tokens = tokenize_line(line_white, glyphs)
            words = tokens_to_words(tokens)
            line_color = bw_color[y:y_end, :]

            n = len(words)
            for start_i in range(n):
                for end_i in range(start_i + 1, n + 1):
                    phrase = " ".join(w for w, _, _ in words[start_i:end_i])
                    if phrase not in wanted or phrase in found:
                        continue
                    x_start = words[start_i][1]
                    x_end = words[end_i - 1][2]
                    pixels = line_color[:, x_start:x_end]
                    if pixels.max() == 0:
                        continue
                    found[phrase] = (pixels, crop_file.name)
                    print(f"  Found '{phrase}' in {crop_file.name} ({pixels.shape[1]}px wide)")

    SPELLS_DIR.mkdir(exist_ok=True)
    for phrase, (pixels, source) in found.items():
        safe_name = phrase.replace(" ", "_")
        out_path = SPELLS_DIR / f"{safe_name}.png"
        cv2.imwrite(str(out_path), pixels)
        spells_meta[phrase] = {
            "file": f"spells/{safe_name}.png",
            "width": int(pixels.shape[1]),
            "height": int(pixels.shape[0]),
            "source": source,
        }

    SPELLS_META_PATH.write_text(json.dumps(spells_meta, indent=2))
    print(f"\nSaved {len(found)} new spell glyphs.")

    missing = wanted - set(found.keys())
    if missing:
        print(f"Not found: {missing}")


if __name__ == "__main__":
    crops_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("output/spell_glyphs/_crops")
    main(crops_dir)
