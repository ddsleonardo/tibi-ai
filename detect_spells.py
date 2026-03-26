"""
detect_spells.py — Detect instant spell casts from the game viewport.

Unlike runes (which appear in the Server Log as "item_use" events), instant
spells leave yellow text in the game viewport:

    "Ashiok Planeswalker casts:"
    "<spell name>"

The text lingers for several frames. The BOTTOMMOST yellow text band in the
fixed spell region is always the most recent cast. We slide each full-phrase
spell glyph over the yellow-normalised line and return the best match.

Usage:
    from detect_spells import detect_spell_cast, load_spell_glyphs

    spell_glyphs = load_spell_glyphs()
    spell = detect_spell_cast(frame_bgr, spell_glyphs)
    # returns spell name string or None
"""

from __future__ import annotations

import cv2
import numpy as np

from ocr_template import GLYPH_HEIGHT
from ocr_template import load_spell_glyphs as _load_all_spell_glyphs

# ---------------------------------------------------------------------------
# Spell region: (x1, y1, x2, y2) in a 2560×1440 frame.
# Covers the yellow "Ashiok Planeswalker casts: / <spell>" text that appears
# roughly above-centre of the game viewport.
# Horizontally tight: centred on absolute x=1242 (TEXT_CENTER_X=98 in crop)
# with ±68px for the widest glyph (exevo gran mas flam, 137px) + 30px padding,
# plus 40px extra on the right to accommodate ±35px player viewport drift.
# Calibrated from frame 130907 of 2026-03-22 01-39-39.mp4.
# ---------------------------------------------------------------------------
SPELL_REGION = (1144, 360, 1380, 475)

# Minimum consecutive rows with yellow content to qualify as a text band
MIN_STREAK_ROWS = 5
# Minimum yellow columns per row to count as "active"
MIN_YELLOW_COLS = 10
# Yellow score threshold (relative, after normalisation)
YELLOW_COL_THRESHOLD = 0.45
# Rows of padding added above/below each detected band before matching.
# Gives y-alignment flexibility without searching the full crop height.
BAND_Y_PAD = 3

# Word-glyph match threshold — lower than server-log (0.90) because the game
# background is busy and introduces noise into the yellow-score image.
# Set conservatively low (0.40); position-constrained search eliminates false
# positives so we can afford a lower threshold for genuine text on busy frames.
SPELL_WORD_THRESHOLD = 0.40


# All known instant spells (must have a glyph registered in words.json)
KNOWN_SPELLS: set[str] = {
    "utani gran hur",
    "utani tempo hur",
    "utito tempo",
    "adevo mas vis",
    "adori gran mort",
    "utamo vita",
    "exura gran",
    "exura gran san",
    "exura vita",
    "exura max vita",
    "exura med ico",
    "exana vita",
    "exana pox",
    "exeta res",
    "exori frigo",
    "exori tera",
    "exori vis",
    "exori gran",
    "exori gran flam",
    "exori gran vis",
    "exori max vis",
    "exori flam",
    "exori max flam",
    "exori mort",
    "exori mas",
    "exori kor",
    "exori amp kor",
    "exori moe",
    "exevo max mort",
    "exevo vis hur",
    "exevo gran vis lux",
    "exevo gran flam hur",
    "exevo gran mas vis",
    "exevo gran mas flam",
    "exevo flam hur",
    "utori mort",
}

# Spells that cannot deal damage — excluded from damage source attribution
# to avoid false positives from stale text (these linger after healing/buff casts)
NON_DAMAGE_SPELLS: set[str] = {
    "utani gran hur",   # haste
    "utani tempo hur",  # haste
    "utito tempo",      # strong haste
    "adevo mas vis",    # magic shield
    "adori gran mort",  # death protection
    "utamo vita",       # mana shield
    "exura gran",       # heal self
    "exura gran san",   # mass healing
    "exura vita",       # heal self
    "exura max vita",   # heal self
    "exura med ico",    # heal self
    "exana vita",       # cure curse
    "exana pox",        # cure poison
    "exeta res",        # remove paralysis
    "exori moe",        # not a damage spell
    "exori kor",        # not a damage spell
}

DAMAGE_SPELLS: set[str] = KNOWN_SPELLS - NON_DAMAGE_SPELLS


def load_spell_glyphs(damage_only: bool = True) -> list[tuple[str, np.ndarray]]:
    """Load word glyphs filtered to known spell phrases only.

    Args:
        damage_only: If True (default), exclude non-damage spells to avoid
                     false positives from stale heal/buff cast text.
    """
    spell_set = DAMAGE_SPELLS if damage_only else KNOWN_SPELLS
    all_glyphs = _load_all_spell_glyphs()
    return [(phrase, img) for phrase, img in all_glyphs if phrase in spell_set]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _yellow_score_norm(crop: np.ndarray) -> np.ndarray:
    """Return a [0,1] float32 image where 1 = vivid yellow, 0 = not yellow."""
    b, g, r = cv2.split(crop.astype(np.float32))
    score = np.clip((r + g) / 2 - b, 0, None)
    mx = float(score.max())
    return (score / mx).astype(np.float32) if mx > 0 else score


def _find_text_bands(yellow_norm: np.ndarray) -> list[tuple[int, int]]:
    """Find contiguous row bands with enough yellow columns.

    Returns list of (y_start, y_end) sorted top-to-bottom.
    """
    active_cols = (yellow_norm >= YELLOW_COL_THRESHOLD).sum(axis=1)
    is_text = active_cols >= MIN_YELLOW_COLS

    bands: list[tuple[int, int]] = []
    in_band = False
    start = 0
    for y, active in enumerate(is_text):
        if active:
            if not in_band:
                start = y
                in_band = True
        else:
            if in_band:
                if y - start >= MIN_STREAK_ROWS:
                    bands.append((start, y - 1))
                in_band = False
    if in_band and len(is_text) - start >= MIN_STREAK_ROWS:
        bands.append((start, len(is_text) - 1))
    return bands


def _best_spell_match(
    region: np.ndarray,
    spell_glyphs: list[tuple[str, np.ndarray]],
    apparent_w: int,
) -> tuple[str | None, float]:
    """Slide each spell glyph over a yellow-normalised band region.

    region is band-padded (height >= GLYPH_HEIGHT + BAND_Y_PAD) so
    matchTemplate has a few y-positions to try, catching the small vertical
    misalignments that occur when peak_row doesn't align perfectly with the
    glyph top.

    Ranks by combined = template_score × width_score, where width_score =
    min(glyph_w, apparent_w) / max(glyph_w, apparent_w).  This rewards
    glyphs whose width matches the visible text span and penalises sub-phrase
    matches (e.g. 'exori gran' matching inside 'exori gran flam' text) as well
    as over-wide glyphs that are too long for the visible text.

    Returns (best_spell_name, best_score).  best_spell_name is None if the
    best combined score is below SPELL_WORD_THRESHOLD.
    """
    best_combined = 0.0
    best_score = 0.0
    best_spell: str | None = None
    rh, rw = region.shape
    for phrase, glyph_f in spell_glyphs:
        gh, gw = glyph_f.shape
        if gw > rw or gh > rh:
            continue
        result = cv2.matchTemplate(region, glyph_f, cv2.TM_CCOEFF_NORMED)
        score = float(result.max())
        if score < SPELL_WORD_THRESHOLD:
            continue
        width_score = min(gw, apparent_w) / max(gw, apparent_w)
        combined = score * width_score
        if combined > best_combined:
            best_combined = combined
            best_score = score
            best_spell = phrase

    if best_combined >= SPELL_WORD_THRESHOLD:
        return best_spell, best_score
    return None, best_score


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def detect_spell_cast(
    frame: np.ndarray,
    spell_glyphs: list[tuple[str, np.ndarray]],
    *,
    region: tuple[int, int, int, int] | None = None,
    debug: bool = False,
) -> str | None:
    """Detect the most recent spell cast visible in the game viewport.

    Args:
        frame:        Full BGR game frame (2560×1440).
        spell_glyphs: Spell phrase glyphs from load_spell_glyphs().
        region:       (x1, y1, x2, y2) crop region override. Falls back to
                      the hardcoded SPELL_REGION if None.
        debug:        If True, print band/match details.

    Returns:
        Spell name string, or None if nothing detected.
    """
    x1, y1, x2, y2 = region if region is not None else SPELL_REGION
    crop = frame[y1:y2, x1:x2]

    yn = _yellow_score_norm(crop)
    bands = _find_text_bands(yn)
    if not bands:
        if debug:
            print("detect_spell_cast: no text bands found")
        return None

    # Try all bands, take the best spell match across all of them.
    # We cannot rely on "bottommost = most recent" because loot messages at the
    # bottom of the crop contain yellow gold-coin numbers that create a false
    # bottommost band below the actual spell text.
    crop_h = yn.shape[0]
    best_spell: str | None = None
    best_score = 0.0
    best_band = bands[-1]
    for b_start, b_end in bands:
        # apparent_w from the peak row of this band
        peak_row = b_start + int(yn[b_start:b_end + 1].max(axis=1).argmax())
        col_max = yn[peak_row, :]
        active = np.where(col_max >= YELLOW_COL_THRESHOLD)[0]
        apparent_w = int(active[-1] - active[0] + 1) if len(active) > 0 else yn.shape[1]

        # Padded region gives matchTemplate a few y-positions to try,
        # avoiding misses when the glyph top sits just outside the band boundary.
        y_top = max(0, b_start - BAND_Y_PAD)
        y_bot = min(crop_h, b_end + 1 + BAND_Y_PAD)
        region = yn[y_top:y_bot, :]

        spell, score = _best_spell_match(region, spell_glyphs, apparent_w)
        if score > best_score:
            best_score = score
            best_spell = spell
            best_band = (b_start, b_end)

    if debug:
        b_start, b_end = best_band
        print(f"detect_spell_cast: {len(bands)} band(s), best band y={b_start}:{b_end}, "
              f"spell={best_spell!r} score={best_score:.3f}")

    return best_spell


# ---------------------------------------------------------------------------
# CLI: test on a single frame image
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Detect spell cast from a frame image")
    parser.add_argument("frame", help="Path to frame image (PNG/JPG)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    spell_glyphs = load_spell_glyphs()
    img = cv2.imread(args.frame)
    if img is None:
        raise FileNotFoundError(args.frame)

    result = detect_spell_cast(img, spell_glyphs, debug=args.debug)
    print(f"Detected spell: {result!r}")
