"""
proficiency.py — Detect and read Tibia's Weapon Proficiency window.

At the start of a hunt the player often opens the Weapon Proficiency window to
show which weapon and which perks are in use. This module:

  1. Locates the window in a frame via template matching on a static "skeleton"
     (the "Weapon Proficiency" title-bar text). The window is draggable, so we
     match anywhere in the frame and translate every field box by the offset
     between where the skeleton matched and where it sat in the reference frame.
  2. Reads the weapon name (top of the left panel).
  3. Reads the selected-perk descriptions (the bottom row of the perk grid; one
     wrapped text block per column, each describing the perk selected in that
     column).

Text is rendered in the same 11px bitmap font as the Server Log, so we reuse the
glyph templates from tibiai.core.ocr. Unlike the Server Log, this text has no timestamp
zone and lines may be centred or left-aligned, so we use a generic line reader
(`_ocr_band`) that matches every glyph in 2D — independent of vertical alignment
— rather than tibiai.core.ocr.ocr_line (which assumes the Server Log layout).

Assets live in font_template/proficiency/:
  skeleton.png  — the title-bar template used for detection
  layout.json   — window geometry (see the file for coordinate conventions)
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from tibiai.core.ocr import (
    GLYPH_HEIGHT,
    MATCH_THRESHOLD,
    MIN_SPACE_GAP,
    WORD_MATCH_THRESHOLD,
    binarize_white,
    load_word_glyphs,
    prepare_glyphs,
)
from tibiai.paths import PROFICIENCY_DIR

PROF_DIR      = PROFICIENCY_DIR
SKELETON_PATH = PROF_DIR / "skeleton.png"
LAYOUT_PATH   = PROF_DIR / "layout.json"

# A text row must have at least this many lit pixels to count (filters single-
# pixel border noise); rows that are almost entirely lit are solid frame lines,
# not text, and are excluded via SOLID_ROW_FRACTION.
MIN_ROW_LIT       = 3
SOLID_ROW_FRACTION = 0.80

# Vertical padding added around a detected line band before glyph matching, so
# ascenders/descenders are never clipped.
BAND_VPAD = 3


# ===========================================================================
# Asset loading
# ===========================================================================

def load_layout(path: Path = LAYOUT_PATH) -> dict:
    return json.loads(path.read_text())


def load_skeleton(path: Path = SKELETON_PATH) -> np.ndarray:
    """Load the detection template as a float32 grayscale image."""
    sk = cv2.imread(str(path))
    if sk is None:
        raise FileNotFoundError(f"Proficiency skeleton not found: {path}")
    return cv2.cvtColor(sk, cv2.COLOR_BGR2GRAY).astype(np.float32)


# ===========================================================================
# Window detection
# ===========================================================================

def detect_window(
    frame: np.ndarray,
    skeleton: np.ndarray,
    threshold: float,
) -> tuple[float, int, int] | None:
    """Search a BGR frame for the proficiency window.

    Returns (score, x, y) where (x, y) is the top-left of the matched skeleton,
    or None if the best match is below threshold.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if gray.shape[0] < skeleton.shape[0] or gray.shape[1] < skeleton.shape[1]:
        return None
    res = cv2.matchTemplate(gray, skeleton, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    if max_val < threshold:
        return None
    return float(max_val), int(max_loc[0]), int(max_loc[1])


# ===========================================================================
# Generic (timestamp-free) line OCR
# ===========================================================================

def _line_bands(bw: np.ndarray) -> list[tuple[int, int]]:
    """Segment a binarized crop into (top, bottom) text-line bands.

    A row belongs to a line if it has >= MIN_ROW_LIT lit pixels and is not a
    solid frame line (>= SOLID_ROW_FRACTION of the width lit). Bands are
    separated by the font's inter-line gap rows.
    """
    w = bw.shape[1]
    row_lit = (bw > 0).sum(axis=1)
    on = (row_lit >= MIN_ROW_LIT) & (row_lit < SOLID_ROW_FRACTION * w)
    bands: list[tuple[int, int]] = []
    y, h = 0, len(on)
    while y < h:
        if on[y]:
            start = y
            while y < h and on[y]:
                y += 1
            bands.append((start, y))
        else:
            y += 1
    return bands


def _ocr_band(
    bw: np.ndarray,
    start: int,
    end: int,
    glyphs,
    word_glyphs,
) -> str:
    """OCR a single text-line band into a string.

    Glyphs are matched in 2D and reduced with max-over-rows, so a line whose
    x-height sits anywhere inside the band still matches — no dependence on the
    exact baseline (which varies with ascenders/descenders per line).
    """
    top = max(0, start - BAND_VPAD)
    bot = min(bw.shape[0], end + BAND_VPAD)
    strip = bw[top:bot, :]
    if strip.shape[0] < GLYPH_HEIGHT:
        pad = np.zeros((GLYPH_HEIGHT, strip.shape[1]), np.uint8)
        pad[: strip.shape[0]] = strip
        strip = pad
    sf = strip.astype(np.float32) / 255.0
    H, W = strip.shape

    # ── Word / phrase glyphs first (they claim large regions confidently) ──
    occupied: list[tuple[int, int]] = []
    word_selected: list[tuple[int, int, str]] = []
    word_hits: list[tuple[int, int, str, float]] = []
    for phrase, padded, left_pad, right_pad in word_glyphs:
        gh, gw = padded.shape
        if gh > H or gw > W:
            continue
        scores = cv2.matchTemplate(sf, padded, cv2.TM_CCOEFF_NORMED)
        best = float(scores.max())
        if best >= WORD_MATCH_THRESHOLD:
            p = int(np.unravel_index(scores.argmax(), scores.shape)[1])
            word_hits.append((p + left_pad, p + gw - right_pad, phrase, best))
    word_hits.sort(key=lambda t: (-t[3], -(t[1] - t[0])))
    for xs, xe, phrase, _ in word_hits:
        if any(xs < oe and xe > ox for ox, oe in occupied):
            continue
        word_selected.append((xs, xe, phrase))
        occupied.append((xs, xe))

    # ── Single-character glyphs, greedily by score ──
    best_at_x: dict[int, tuple[str, int, int, float]] = {}
    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gh > H or gw > W:
            continue
        col_max = cv2.matchTemplate(sf, glyph_f, cv2.TM_CCOEFF_NORMED).max(axis=0)
        for p in np.where(col_max >= MATCH_THRESHOLD)[0]:
            p = int(p)
            xs, xe, score = p + 1, p + gw - 1, float(col_max[p])
            if any(xs < oe and xe > ox for ox, oe in occupied):
                continue
            if xs not in best_at_x or score > best_at_x[xs][3]:
                best_at_x[xs] = (char, xs, xe, score)

    char_selected: list[tuple[int, int, str]] = []
    accepted = list(occupied)
    for char, xs, xe, _ in sorted(best_at_x.values(), key=lambda t: -t[3]):
        if any(xs < oe and xe >= ox for ox, oe in accepted):
            continue
        char_selected.append((xs, xe, char))
        accepted.append((xs, xe))

    tokens = sorted(word_selected + char_selected, key=lambda t: t[0])
    parts: list[str] = []
    for i, (xs, _xe, text) in enumerate(tokens):
        if i > 0 and xs - tokens[i - 1][1] >= MIN_SPACE_GAP:
            parts.append(" ")
        parts.append(text)
    return "".join(parts).strip()


def ocr_region(frame: np.ndarray, box: tuple[int, int, int, int], glyphs, word_glyphs) -> list[str]:
    """OCR every text line inside an absolute (x, y, w, h) box. Returns one
    string per non-empty line, top to bottom."""
    x, y, w, h = box
    crop = frame[y : y + h, x : x + w]
    if crop.size == 0:
        return []
    bw = binarize_white(crop)
    lines: list[str] = []
    for start, end in _line_bands(bw):
        text = _ocr_band(bw, start, end, glyphs, word_glyphs)
        if text:
            lines.append(text)
    return lines


# ===========================================================================
# High-level reading
# ===========================================================================

def _translate(box, dx: int, dy: int):
    x, y, w, h = box
    return (x + dx, y + dy, w, h)


def read_proficiency(
    frame: np.ndarray,
    match_xy: tuple[int, int],
    layout: dict,
    glyphs,
    word_glyphs,
) -> dict:
    """Read weapon name + selected perks from a frame in which the window was
    detected at match_xy (skeleton top-left).

    Returns {"weapon": str, "perks": [{"column": int, "text": str}, ...]}.

    Perks keep their 0-based column index because a column maps directly to a
    proficiency tier — a locked/unselected column in the middle would otherwise
    shift every following perk onto the wrong tier when empties are dropped.
    """
    ref_x, ref_y = layout["skeleton_ref"]
    dx, dy = match_xy[0] - ref_x, match_xy[1] - ref_y

    weapon_lines = ocr_region(frame, _translate(layout["weapon_name"], dx, dy), glyphs, word_glyphs)
    weapon = " ".join(weapon_lines).strip()

    p = layout["perks"]
    perks: list[dict] = []
    for column, left in enumerate(p["cell_left"]):
        box = (left - p["cell_pad_left"] + dx, p["y"] + dy, p["cell_w"], p["h"])
        lines = ocr_region(frame, box, glyphs, word_glyphs)
        text = " ".join(lines).strip()
        if text:
            perks.append({"column": column, "text": text})

    return {"weapon": weapon, "perks": perks}


def load_ocr_assets():
    """Convenience: load the glyph + word-glyph templates once for reuse."""
    return prepare_glyphs(), load_word_glyphs()
