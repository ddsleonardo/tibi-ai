"""
Template-matching OCR for Tibia's fixed-width bitmap font.

Uses cv2.matchTemplate to slide each 11px glyph across binarized game lines,
then picks the best non-overlapping matches left to right.

Usage:
    python ocr_template.py <frame_image>
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
GLYPH_DIR = Path("font_template/glyphs")
GLYPH_META = Path("font_template/glyphs.json")

GAME_LINE_STRIDE = 13     # 11 content + 2 gap
GLYPH_HEIGHT = 11
MIN_SPACE_GAP = 4         # gap >= 4 px = word space
BRIGHTNESS_THRESHOLD = 80
MATCH_THRESHOLD = 0.90     # minimum matchTemplate score


# ---------------------------------------------------------------------------
# Load glyphs
# ---------------------------------------------------------------------------
def load_glyphs(meta_path: Path, glyph_dir: Path) -> list[tuple[str, np.ndarray]]:
    with open(meta_path) as f:
        meta = json.load(f)

    glyphs = []
    for char, info in meta.items():
        if info["file"] is None:
            continue
        img_path = glyph_dir.parent / info["file"]
        img = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        _, bw = cv2.threshold(img, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
        glyphs.append((char, bw.astype(np.float32) / 255.0))

    return glyphs


# ---------------------------------------------------------------------------
# Binarize game frame
# ---------------------------------------------------------------------------
def binarize_frame(frame: np.ndarray) -> np.ndarray:
    if len(frame.shape) == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame
    _, bw = cv2.threshold(gray, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
    return bw


# ---------------------------------------------------------------------------
# Detect lines (require at least 5 bright pixels to avoid stray noise)
# ---------------------------------------------------------------------------
def detect_lines(bw: np.ndarray) -> list[int]:
    # Use only the first 30 columns (timestamps) to detect rows
    row_sums = np.sum(bw[:, :30], axis=1) // 255
    h = bw.shape[0]
    lines = []
    y = 0
    while y < h:
        if row_sums[y] >= 5:
            lines.append(y - 1)
            y += GAME_LINE_STRIDE
        else:
            y += 1

    print(lines)
    return lines


# ---------------------------------------------------------------------------
# OCR one line using matchTemplate
# ---------------------------------------------------------------------------
def ocr_line(bw_line: np.ndarray,
             glyphs: list[tuple[str, np.ndarray]]) -> str:
    """Slide every glyph across the line, collect hits, resolve left-to-right."""
    line_h, line_w = bw_line.shape
    if line_h < GLYPH_HEIGHT:
        return ""

    line_f = bw_line.astype(np.float32) / 255.0

    # Collect all match candidates: (x, width, char, score)
    candidates = []

    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gw > line_w or gh > line_h:
            continue

        result = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)

        # Find all positions above threshold
        locations = np.where(result[0] >= MATCH_THRESHOLD)[0]
        for x in locations:
            score = result[0, x]
            candidates.append((x, gw, char, float(score)))

    if not candidates:
        return ""

    # Sort by x position, then by score descending (for ties)
    candidates.sort(key=lambda c: (c[0], -c[3]))

    # Greedy left-to-right: pick the highest-scoring non-overlapping match at each position
    # Group candidates by x position
    from collections import defaultdict
    by_x = defaultdict(list)
    for x, gw, char, score in candidates:
        by_x[x].append((gw, char, score))

    # For each x, keep only the best candidate
    best_at_x = {}
    for x, options in by_x.items():
        # Pick highest score, prefer wider glyphs on tie
        best = max(options, key=lambda o: (o[2], o[0]))
        best_at_x[x] = best  # (width, char, score)

    # Greedy non-overlapping selection, left to right
    sorted_xs = sorted(best_at_x.keys())
    selected = []  # (x, width, char)
    occupied_until = -1

    for x in sorted_xs:
        if x < occupied_until:
            continue
        gw, char, score = best_at_x[x]
        selected.append((x, gw, char))
        occupied_until = x + gw

    # Build text with space detection
    parts = []
    for i, (x, gw, char) in enumerate(selected):
        if i > 0:
            gap = x - (selected[i - 1][0] + selected[i - 1][1])
            if gap >= MIN_SPACE_GAP:
                parts.append(" ")
        parts.append(char)

    return "".join(parts)


# ---------------------------------------------------------------------------
# Full OCR
# ---------------------------------------------------------------------------
def ocr_frame(frame_path: str, glyph_meta: Path = GLYPH_META,
              glyph_dir: Path = GLYPH_DIR) -> list[str]:
    frame = cv2.imread(frame_path)
    if frame is None:
        raise FileNotFoundError(f"Cannot load {frame_path}")

    glyphs = load_glyphs(glyph_meta, glyph_dir)

    r_glyph = None
    t_glyph = None
    for i, glyph in enumerate(glyphs):
        if glyph[0] == 'r':
            r_glyph = glyph
        if glyph[0] == 't':
            t_glyph = glyph
        # Add a right border of 1 pixel
        glyph = (glyph[0], np.pad(glyph[1], ((0, 0), (0, 1)), mode='constant', constant_values=0))
        glyphs[i] = glyph

    # Build the "rt" and "tt" glyphs
    rt_glyph = ("rt", np.concatenate([r_glyph[1], t_glyph[1]], axis=1))
    tt_glyph = ("tt", np.concatenate([t_glyph[1], t_glyph[1]], axis=1))

    glyphs.append(rt_glyph)
    glyphs.append(tt_glyph)

    bw = binarize_frame(frame)
    lines_y = detect_lines(bw)

    results = []
    for y in lines_y:
        y_end = min(y + GLYPH_HEIGHT, bw.shape[0])
        bw_line = bw[y:y_end, :]
        text = ocr_line(bw_line, glyphs)
        if text.strip():
            results.append(text)
    return results


def main():
    parser = argparse.ArgumentParser(description="Template-matching OCR for Tibia")
    parser.add_argument("frame", help="Path to a cropped game frame image")
    parser.add_argument("--glyphs-dir", default=str(GLYPH_DIR))
    parser.add_argument("--glyphs-meta", default=str(GLYPH_META))
    args = parser.parse_args()

    lines = ocr_frame(args.frame,
                      glyph_meta=Path(args.glyphs_meta),
                      glyph_dir=Path(args.glyphs_dir))

    print(f"\n--- OCR Result ({len(lines)} lines) ---\n")
    for i, line in enumerate(lines, 1):
        print(f"  {i:2d}: {line}")


if __name__ == "__main__":
    main()
