"""
One-time script: extract word-level glyph templates from video crops.

For each wanted phrase (single word or multi-word spell name), finds its first
clean occurrence in a crop image, crops the colored (yellow) binarized pixel
strip, and registers it in words.json.
Spell text is always yellow, so the colored binarization path gives cleaner templates.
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

# Individual spell words (single-word phrases)
WANTED_WORDS = {
    "utani", "gran", "hur", "adevo", "mas", "vis", "exura", "san",
    "exori", "frigo", "tera", "max", "flam", "exevo", "mort", "lux", "utori",
}

# Full spell names (multi-word phrases)
WANTED_SPELLS = {
    "utani gran hur",
    "adevo mas vis",
    "exura gran san",
    "exori frigo",
    "exori tera",
    "exori vis",
    "exori gran vis",
    "exori max vis",
    "exori flam",
    "exevo max mort",
    "exori mort",
    "exevo vis hur",
    "exevo gran vis lux",
    "exevo gran flam hur",
    "exevo gran mas vis",
    "exevo flam hur",
    "exori max flam",
    "utori mort",
    "exevo gran mas flam",
}

WANTED = WANTED_WORDS | WANTED_SPELLS

WORDS_META_PATH = Path("font_template/words.json")
WORDS_DIR = Path("font_template/words")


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

    words_meta = json.loads(WORDS_META_PATH.read_text()) if WORDS_META_PATH.exists() else {}

    already_have = set(words_meta.keys())
    wanted = WANTED - already_have
    if not wanted:
        print("All words already in words.json.")
        return

    found: dict[str, tuple[np.ndarray, str]] = {}  # word -> (pixels, source)

    for crop_file in sorted(crops_dir.glob("*.png")):
        if not wanted - set(found.keys()):
            break

        crop = cv2.imread(str(crop_file))
        if crop is None:
            continue

        # Use white binarization (with bg subtraction) for line detection,
        # since timestamps/player names are white.
        cleaned = remove_background(crop, bg)
        bw_white = binarize_white(cleaned)
        lines_y = detect_lines(bw_white)

        # Colored binarization on raw crop (no bg subtraction needed —
        # the color filter already rejects dark background pixels).
        bw_color = binarize_colored(crop)

        for y in lines_y:
            y_end = min(y + GLYPH_HEIGHT, bw_white.shape[0])

            # Tokenize using white binarization (char glyphs trained on white text)
            line_white = bw_white[y:y_end, :]
            tokens = tokenize_line(line_white, glyphs)
            words = tokens_to_words(tokens)
            line_color = bw_color[y:y_end, :]

            # Check every window of consecutive words for a phrase match
            n = len(words)
            for start_i in range(n):
                for end_i in range(start_i + 1, n + 1):
                    phrase = " ".join(w for w, _, _ in words[start_i:end_i])
                    if phrase not in wanted or phrase in found:
                        continue
                    x_start = words[start_i][1]
                    x_end = words[end_i - 1][2]
                    pixels = line_color[:, x_start:x_end]
                    # Only accept if the colored strip actually has pixels
                    # (confirms the text is yellow, not white)
                    if pixels.max() == 0:
                        continue
                    found[phrase] = (pixels, crop_file.name)
                    print(f"  Found '{phrase}' in {crop_file.name} ({pixels.shape[1]}px wide)")

    WORDS_DIR.mkdir(exist_ok=True)
    for word, (pixels, source) in found.items():
        safe_name = word.replace(" ", "_")
        out_path = WORDS_DIR / f"spell_{safe_name}.png"
        cv2.imwrite(str(out_path), pixels)
        words_meta[word] = {
            "file": f"words/spell_{safe_name}.png",
            "width": int(pixels.shape[1]),
            "height": int(pixels.shape[0]),
            "source": source,
        }

    WORDS_META_PATH.write_text(json.dumps(words_meta, indent=2))
    print(f"\nSaved {len(found)} new word glyphs.")

    missing = wanted - set(found.keys())
    if missing:
        print(f"Not found: {missing}")


if __name__ == "__main__":
    crops_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("output/2026-03-23 00-49-15/_crops")
    main(crops_dir)
