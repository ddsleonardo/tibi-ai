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
from collections import defaultdict

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
GLYPH_DIR = Path("font_template/glyphs")
GLYPH_META = Path("font_template/glyphs.json")
BG_TEMPLATE = Path("font_template/bg_template.png")

GAME_LINE_STRIDE = 13     # 11 content + 2 gap
GLYPH_HEIGHT = 11
MIN_SPACE_GAP = 3         # gap >= 3 px = word space
MAX_GAP_FILL = 20         # gaps wider than this are not filled (real space or multi-char miss)
MIN_FILL_SCORE = 0.70     # minimum match score to accept a gap-fill char (rejects noise)
NORMAL_SPACE_WIDTH = 7    # px; gaps wider than this are suspiciously large (missed char)
MIN_FILL_SCORE_WIDE = 0.55  # lower threshold for suspiciously wide gaps only
BRIGHTNESS_THRESHOLD = 80
MATCH_THRESHOLD = 0.90      # minimum score for single-char glyphs
WORD_MATCH_THRESHOLD = 0.85 # minimum score for word-level glyphs (lower = more tolerant of noise)
BG_DIFF_THRESHOLD = 30    # max per-channel distance to count as background

WORDS_META = Path("font_template/words.json")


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
# Load word glyphs
# ---------------------------------------------------------------------------
def load_word_glyphs(meta_path: Path = WORDS_META,
                     spells_only: bool = False) -> list[tuple[str, np.ndarray]]:
    """Load word-level glyph templates from words.json.

    spells_only=True  — return only entries whose file is prefixed with "spell_"
                        (used by detect_spells.py).
    spells_only=False — return only non-spell entries (used by extract_log.py so
                        that spell fragments like "hur" cannot corrupt server log
                        OCR by matching substrings of normal English words).

    Returns list of (phrase, float32_image) sorted longest-phrase-first so
    that longer anchors take priority over shorter sub-phrases in matching.
    """
    if not meta_path.exists():
        return []
    with open(meta_path) as f:
        meta = json.load(f)

    word_glyphs = []
    for phrase, info in meta.items():
        is_spell = info["file"].startswith("words/spell_")
        if is_spell != spells_only:
            continue
        img_path = meta_path.parent / info["file"]
        img = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        _, bw = cv2.threshold(img, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
        word_glyphs.append((phrase, bw.astype(np.float32) / 255.0))

    # Longest phrase first — ensures "attack by" beats "attack" in overlap resolution
    word_glyphs.sort(key=lambda g: -len(g[0]))
    return word_glyphs


# ---------------------------------------------------------------------------
# Background removal
# ---------------------------------------------------------------------------
def load_bg_template(path: Path = BG_TEMPLATE) -> np.ndarray | None:
    img = cv2.imread(str(path))
    return img


def remove_background(frame: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """Zero out pixels that match the background template."""
    h = min(frame.shape[0], bg.shape[0])
    w = min(frame.shape[1], bg.shape[1])
    diff = np.abs(frame[:h, :w].astype(np.int16) - bg[:h, :w].astype(np.int16))
    mask = np.max(diff, axis=2) <= BG_DIFF_THRESHOLD
    cleaned = frame.copy()
    cleaned[:h, :w][mask] = 0
    return cleaned


# ---------------------------------------------------------------------------
# Binarize game frame
# ---------------------------------------------------------------------------
def binarize_white(frame: np.ndarray) -> np.ndarray:
    """Binarize for white text: simple grayscale threshold."""
    if len(frame.shape) == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame
    _, bw = cv2.threshold(gray, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
    return bw


def binarize_colored(frame: np.ndarray) -> np.ndarray:
    """Binarize for colored text (green/yellow): zero out neutral gray background,
    then threshold on what remains."""
    if len(frame.shape) != 3:
        return binarize_white(frame)
    # Background is neutral gray ~BGR(70,70,70). Colored text has at least
    # one channel much brighter than the others. Zero out pixels where all
    # channels are below 120 (background + dark noise), keeping any pixel
    # where at least one channel is clearly bright.
    mask = np.all(frame < 120, axis=2)
    cleaned = frame.copy()
    cleaned[mask] = 0
    gray = cv2.cvtColor(cleaned, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 30, 255, cv2.THRESH_BINARY)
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

    return lines


# ---------------------------------------------------------------------------
# Word glyph false-space guard
# ---------------------------------------------------------------------------
def has_false_space(line_f: np.ndarray, x: int, glyph_f: np.ndarray) -> bool:
    """Return True if the word glyph crosses a pixel-space it shouldn't.

    A "false space" is any column that is fully black in the image region
    (meaning there is a gap/space between characters there) but has white
    pixels in the template (meaning the template expects a character there).
    This catches cases like "due to an" matching "due to a[c]ritical" where
    the template's 'n' column would land on an image space column.
    """
    gw = glyph_f.shape[1]
    img_region    = line_f[:, x : x + gw]
    img_col_sums  = np.sum(img_region, axis=0)   # 0.0 = fully black column
    tmpl_col_sums = np.sum(glyph_f,   axis=0)    # 0.0 = template column empty
    return bool(np.any((img_col_sums == 0) & (tmpl_col_sums > 0)))


# ---------------------------------------------------------------------------
# OCR one line using matchTemplate
# ---------------------------------------------------------------------------
def ocr_line(bw_line: np.ndarray,
             glyphs: list[tuple[str, np.ndarray]],
             word_glyphs: list[tuple[str, np.ndarray]] | None = None) -> tuple[str, int]:
    """Slide glyphs across the line, resolve left-to-right.

    Two-phase matching:
      Phase 1 — word glyphs (WORD_MATCH_THRESHOLD).  Longer phrases are tried
                first; matched regions are locked and excluded from Phase 2.
      Phase 2 — single-char glyphs (MATCH_THRESHOLD) on the remaining gaps.

    Results from both phases are merged in x-order to build the final string.
    """
    line_h, line_w = bw_line.shape
    if line_h < GLYPH_HEIGHT:
        return "", -1

    line_f = bw_line.astype(np.float32) / 255.0

    # ------------------------------------------------------------------
    # Phase 1: word glyphs
    # ------------------------------------------------------------------
    word_selected: list[tuple[int, int, str]] = []  # (x, width, phrase)

    if word_glyphs:
        word_candidates: list[tuple[int, int, str, float]] = []
        for phrase, glyph_f in word_glyphs:  # already sorted longest-first
            gh, gw = glyph_f.shape
            if gw > line_w or gh > line_h:
                continue
            result = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)
            for x in np.where(result[0] >= WORD_MATCH_THRESHOLD)[0]:
                x_int = int(x)
                if has_false_space(line_f, x_int, glyph_f):
                    continue
                word_candidates.append((x_int, gw, phrase, float(result[0, x])))

        if word_candidates:
            word_candidates.sort(key=lambda c: (c[0], -c[3]))
            word_by_x: dict[int, list] = defaultdict(list)
            for x, gw, phrase, score in word_candidates:
                word_by_x[x].append((gw, phrase, score))
            word_best_at_x = {
                x: max(opts, key=lambda o: (round(o[2] / 0.05) * 0.05, o[0]))
                for x, opts in word_by_x.items()
            }
            occupied_until = -1
            for x in sorted(word_best_at_x.keys()):
                if x < occupied_until:
                    continue
                gw, phrase, _ = word_best_at_x[x]
                word_selected.append((x, gw, phrase))
                occupied_until = x + gw

    occupied = [(x, x + gw) for x, gw, _ in word_selected]

    # ------------------------------------------------------------------
    # Phase 2: char glyphs, skipping occupied regions
    # ------------------------------------------------------------------
    candidates: list[tuple[int, int, str, float]] = []
    glyph_results: list[tuple[int, str, np.ndarray]] = []  # (gw, char, full_row)

    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gw > line_w or gh > line_h:
            continue
        result = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)
        row = result[0]
        glyph_results.append((gw, char, row))
        for x in np.where(row >= MATCH_THRESHOLD)[0]:
            x_int = int(x)
            x_end = x_int + gw
            if any(x_int < o[1] and x_end > o[0] for o in occupied):
                continue
            candidates.append((x_int, gw, char, float(row[x])))

    char_selected: list[tuple[int, int, str]] = []
    if candidates:
        candidates.sort(key=lambda c: (c[0], -c[3]))
        by_x: dict[int, list] = defaultdict(list)
        for x, gw, char, score in candidates:
            by_x[x].append((gw, char, score))
        best_at_x = {
            x: max(opts, key=lambda o: (round(o[2] / 0.05) * 0.05, o[0]))
            for x, opts in by_x.items()
        }
        occupied_until = -1
        for x in sorted(best_at_x.keys()):
            if x < occupied_until:
                continue
            gw, char, _ = best_at_x[x]
            char_selected.append((x, gw, char))
            occupied_until = x + gw

    # ------------------------------------------------------------------
    # Merge + gap filling
    # ------------------------------------------------------------------
    all_tokens = sorted(word_selected + char_selected, key=lambda t: t[0])
    if not all_tokens:
        return "", -1

    # Fill false spaces: gaps with white pixels but no matched glyph.
    # Re-use stored result rows to find the best char (below threshold) that fits.
    filled = list(all_tokens)
    i = 0
    while i < len(filled) - 1:
        prev_x, prev_gw, _ = filled[i]
        curr_x = filled[i + 1][0]
        gap_start = prev_x + prev_gw
        gap_end = curr_x
        gap_size = gap_end - gap_start
        if MIN_SPACE_GAP <= gap_size <= MAX_GAP_FILL and np.any(line_f[:, gap_start:gap_end] > 0):
            best_score = -1.0
            best_match: tuple[int, int, str] | None = None
            for gw, char, row in glyph_results:
                x_lo = gap_start
                x_hi = gap_end - gw
                if x_lo > x_hi or x_hi >= len(row):
                    continue
                sub = row[x_lo : x_hi + 1]
                idx = int(np.argmax(sub))
                score = float(sub[idx])
                if score > best_score:
                    best_score = score
                    best_match = (x_lo + idx, gw, char)
            score_threshold = MIN_FILL_SCORE if gap_size <= NORMAL_SPACE_WIDTH else MIN_FILL_SCORE_WIDE
            if best_match is not None and best_score >= score_threshold:
                filled.insert(i + 1, best_match)
                continue  # re-check gap before newly inserted token
        i += 1
    all_tokens = filled

    parts = []
    for i, (x, gw, text) in enumerate(all_tokens):
        if i > 0:
            gap = x - (all_tokens[i - 1][0] + all_tokens[i - 1][1])
            if gap >= MIN_SPACE_GAP:
                parts.append(" ")
        parts.append(text)

    first_x = all_tokens[0][0]
    return "".join(parts), first_x


# ---------------------------------------------------------------------------
# Prepare glyphs (load once, reuse across frames)
# ---------------------------------------------------------------------------
def prepare_glyphs(glyph_meta: Path = GLYPH_META,
                   glyph_dir: Path = GLYPH_DIR) -> list[tuple[str, np.ndarray]]:
    """Load glyphs and prepare them for matching (padding + ligatures)."""
    glyphs = load_glyphs(glyph_meta, glyph_dir)

    r_glyph = None
    t_glyph = None
    f_glyph = None
    for i, glyph in enumerate(glyphs):
        if glyph[0] == 'r':
            r_glyph = glyph
        if glyph[0] == 't':
            t_glyph = glyph
        if glyph[0] == "f":
            f_glyph = glyph
        # Add a right border of 1 pixel (2 for narrow '1' to avoid false spaces)
        pad = 2 if glyph[0] == '1' else 1
        glyph = (glyph[0], np.pad(glyph[1], ((0, 0), (0, pad)), mode='constant', constant_values=0))
        glyphs[i] = glyph

    # Build the "rt" and "tt" glyphs
    rt_glyph = ("rt", np.concatenate([r_glyph[1], t_glyph[1]], axis=1))
    tt_glyph = ("tt", np.concatenate([t_glyph[1], t_glyph[1]], axis=1))
    rf_glyph = ("rf", np.concatenate([r_glyph[1], f_glyph[1]], axis=1))
    ff_glyph = ("ff", np.concatenate([f_glyph[1], f_glyph[1]], axis=1))

    glyphs.append(rt_glyph)
    glyphs.append(tt_glyph)
    glyphs.append(rf_glyph)
    glyphs.append(ff_glyph)

    return glyphs


# ---------------------------------------------------------------------------
# Full OCR
# ---------------------------------------------------------------------------
def ocr_crop(frame: np.ndarray,
             glyphs: list[tuple[str, np.ndarray]],
             bg: np.ndarray | None = None,
             word_glyphs: list[tuple[str, np.ndarray]] | None = None) -> list[tuple[str, int]]:
    """OCR a BGR frame crop. Returns list of text lines.

    When a background template is provided it is subtracted first, which
    removes static UI elements and makes the white-text binarization
    sufficient for both white and coloured (green/yellow) text.  The
    separate coloured-text pass is only needed when no background template
    is available.
    """
    if bg is not None:
        frame = remove_background(frame, bg)
        bw = binarize_white(frame)
        lines_y = detect_lines(bw)
        results = []
        for y in lines_y:
            y_end = min(y + GLYPH_HEIGHT, bw.shape[0])
            text, first_x = ocr_line(bw[y:y_end, :], glyphs, word_glyphs)
            if text.strip():
                results.append((text, first_x))
        return results

    # No background template: fall back to two-pass (white + coloured).
    bw_white = binarize_white(frame)
    bw_color = binarize_colored(frame)
    lines_y = detect_lines(bw_white)
    results = []
    for y in lines_y:
        y_end = min(y + GLYPH_HEIGHT, bw_white.shape[0])
        text_w, first_x_w = ocr_line(bw_white[y:y_end, :], glyphs, word_glyphs)
        text_c, first_x_c = ocr_line(bw_color[y:y_end, :], glyphs, word_glyphs)
        if len(text_w) >= len(text_c):
            text, first_x = text_w, first_x_w
        else:
            text, first_x = text_c, first_x_c
        if text.strip():
            results.append((text, first_x))
    return results


def ocr_frame(frame_path: str, glyph_meta: Path = GLYPH_META,
              glyph_dir: Path = GLYPH_DIR,
              bg_path: Path = BG_TEMPLATE,
              words_meta: Path = WORDS_META) -> list[str]:
    """OCR a frame image file. Convenience wrapper around ocr_crop."""
    frame = cv2.imread(frame_path)
    if frame is None:
        raise FileNotFoundError(f"Cannot load {frame_path}")
    glyphs = prepare_glyphs(glyph_meta, glyph_dir)
    bg = load_bg_template(bg_path)
    word_glyphs = load_word_glyphs(words_meta)
    return ocr_crop(frame, glyphs, bg, word_glyphs)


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
    for i, (text, first_x) in enumerate(lines, 1):
        print(f"  {i:2d} [x={first_x:3d}]: {text}")


if __name__ == "__main__":
    main()
