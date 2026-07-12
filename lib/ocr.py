"""
ocr.py — Template-matching OCR for Tibia's fixed-width bitmap font.

Overview
--------
Tibia renders its Server Log and Local Chat in a fixed-width bitmap font where
every glyph is exactly 11 pixels tall and spaced on a 13-pixel stride (11 px
content + 2 px gap). This predictable layout lets us use cv2.matchTemplate to
slide each glyph image across a binarized line strip and find exact or
near-exact matches, avoiding the complexity of general-purpose OCR engines.

Pipeline for a single frame
----------------------------
1. Background subtraction  — remove the static UI chrome so only text remains.
2. Binarization            — convert to black/white so template matching works.
3. Line detection          — find the y-positions of occupied text rows.
4. Per-line OCR            — ocr_line() does the heavy lifting:
     a. Trim line to the first all-empty 25-column window after x=60.
     b. Match word/phrase glyphs first (they cover large regions confidently).
     c. Match single-character glyphs; greedily pick by score.
     d. Insert spaces wherever the gap between tokens is ≥ 3 px.
5. Continuation detection  — flag lines that have no text in the first 12
   columns; in Tibia these are message continuations indented to the right.

Glyph format
------------
All glyph images are stored as 11 × W grayscale PNGs in font_template/.
load_glyphs() reads them and converts to float32 [0.0, 1.0] for use with
cv2.matchTemplate (TM_CCOEFF_NORMED, which expects float32 input).

prepare_glyphs() adds 1–2 columns of padding on each side of every character
glyph. This padding serves two purposes:
  • It gives matchTemplate a few pixels of context around the glyph edges,
    which improves scores on characters like 'r' or 'f' that sit flush to
    neighbouring characters.
  • It encodes the expected gap between adjacent characters, so the x-position
    reported by argmax() can be converted to an absolute pixel position simply
    by adding the left pad width.

Word/phrase glyphs (words.json, spells.json) are stored unpadded; their padding
is encoded in the JSON as left_pad / right_pad and applied at match time. This
lets different phrases use different context widths without baking it into the
image files.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# Paths — relative to the project root (where this file lives)
# ---------------------------------------------------------------------------
GLYPH_DIR   = Path("font_template/glyphs")
GLYPH_META  = Path("font_template/glyphs.json")
WORDS_META  = Path("font_template/words.json")
SPELLS_META = Path("font_template/spells.json")
BG_TEMPLATE = Path("font_template/bg_template.png")

# ---------------------------------------------------------------------------
# Tuning constants
# ---------------------------------------------------------------------------
GLYPH_HEIGHT       = 11    # every glyph is exactly 11 px tall
GAME_LINE_STRIDE   = 13    # 11 px content + 2 px gap between rows

BRIGHTNESS_THRESHOLD = 80  # grayscale value above which a pixel is "lit"
BG_DIFF_THRESHOLD    = 30  # max per-channel delta still considered background

# matchTemplate (TM_CCOEFF_NORMED) returns scores in [-1, 1].
# Scores near 1.0 mean the template aligns almost perfectly with that region.
WORD_MATCH_THRESHOLD = 0.90   # minimum score to accept a word/phrase glyph hit
MATCH_THRESHOLD      = 0.85   # minimum score to accept a single-character hit
                               # (slightly lower than the old 0.90 so we prefer
                               # a slightly wrong character over a blank gap)

MIN_SPACE_GAP = 4   # pixel gap between two tokens that counts as a word space
                    # (Tibia's space character is 4px wide; gaps of exactly 3px
                    # are natural inter-character spacing, not word boundaries)

# Known merged-word artefacts where the inter-word gap is exactly 3px (one
# pixel below MIN_SPACE_GAP).  Applied as a final pass in ocr_line().
_MERGED_WORD_FIXES: dict[str, str] = {
    "yourselffor": "yourself for",
    "himselffor": "himself for",
    "itselffor": "itself for",
}

# Characters that can appear in the timestamp zone (first LINE_END_START pixels).
# Everything else is only matched against the message zone to save matchTemplate calls.
TIMESTAMP_CHARS = frozenset('0123456789:')

# For the line-end detector: we scan for a run of this many consecutive
# all-empty columns to decide the message has ended.
LINE_END_WINDOW = 25   # px — must be wide enough to skip descenders / accents
LINE_END_START  = 60   # px — skip the timestamp area at the left edge

# A continuation line in Tibia is indented; the first 12 columns are blank.
# We require fewer than 3% of those 132 (= 12×11) pixels to be lit.
CONTINUATION_COLS      = 12
CONTINUATION_THRESHOLD = 0.03   # fraction of pixels that may be lit

# When picking among word-glyph hits at the same x-position, we treat two
# scores as "tied" if they differ by less than this amount, then prefer the
# longer phrase.
WORD_TIE_MARGIN = 0.005

# A "perfect run" for learn_word_glyphs.py: every character in the run must
# score at or above this value for the run to be considered a candidate glyph.
PERFECT_SCORE_THRESHOLD = 0.9999

# Threshold used in the wide-net glyph discovery scan (ocr_sample.py).
# Lower than WORD_MATCH_THRESHOLD so marginal matches are flagged for review.
WORD_DISCOVERY_THRESHOLD = 0.90


# ===========================================================================
# Glyph loading
# ===========================================================================

def load_glyphs(meta_path: Path = GLYPH_META,
                glyph_dir: Path = GLYPH_DIR) -> list[tuple[str, np.ndarray]]:
    """Load all character glyphs (including ligatures) from glyphs.json.

    Returns a list of (character, image_f32) pairs where image_f32 is a
    float32 array in [0, 1]. Entries with file=null (e.g. space) are skipped.
    """
    with open(meta_path) as f:
        meta = json.load(f)

    glyphs = []
    for char, info in meta.items():
        if info["file"] is None:
            continue   # space has no image — handled by gap detection
        img_path = meta_path.parent / info["file"]
        img = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        # Threshold to strict black/white so match scores aren't diluted by
        # anti-aliasing or compression artefacts in the PNG.
        _, bw = cv2.threshold(img, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
        glyphs.append((char, bw.astype(np.float32) / 255.0))

    return glyphs


def _load_phrase_glyphs(meta_path: Path) -> list[tuple[str, np.ndarray, int, int]]:
    """Shared loader for words.json and spells.json.

    Returns (phrase, image_f32, left_pad, right_pad) tuples, sorted
    longest-phrase-first so that longer anchors always take priority when
    matching — e.g. "Bounty Talisman Effect: More Damage Dealt" is tried
    before "Bounty" so it can claim the whole region.

    The image is returned unpadded. Padding is applied at match time in
    ocr_line() using the left_pad / right_pad values. This lets us store
    context-window sizes in the JSON rather than baking them into the image.

    If left_pad / right_pad fields are absent (e.g. in an older spells.json),
    we fall back to 3 on each side.
    """
    if not meta_path.exists():
        return []
    with open(meta_path) as f:
        meta = json.load(f)

    result = []
    for phrase, info in meta.items():
        img_path = meta_path.parent / info["file"]
        img = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        _, bw = cv2.threshold(img, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
        left_pad  = info.get("left_pad",  3)
        right_pad = info.get("right_pad", 3)
        img_f = bw.astype(np.float32) / 255.0
        # Pre-pad once at load time so ocr_line() can use the image directly
        # without allocating a new array on every line of every crop.
        padded = np.pad(img_f, ((0, 0), (left_pad, right_pad)))
        result.append((phrase, padded, left_pad, right_pad))

    # Longest first so greedy left-to-right sweep picks the most specific match.
    result.sort(key=lambda g: -len(g[0]))
    return result


def load_word_glyphs(
    meta_path: Path = WORDS_META,
    blacklist: set[str] | None = None,
) -> list[tuple[str, np.ndarray, int, int]]:
    """Load word/phrase glyphs from words.json, excluding any phrase in `blacklist`."""
    glyphs = _load_phrase_glyphs(meta_path)
    if not blacklist:
        return glyphs
    return [g for g in glyphs if g[0] not in blacklist]


def load_spell_glyphs(meta_path: Path = SPELLS_META) -> list[tuple[str, np.ndarray, int, int]]:
    """Load spell-name glyphs from spells.json."""
    return _load_phrase_glyphs(meta_path)


def scan_word_glyph_matches(
    line_strips: list[np.ndarray],
    word_glyphs: list[tuple[str, np.ndarray, int, int]],
    threshold: float = WORD_DISCOVERY_THRESHOLD,
) -> list[tuple[str, float]]:
    """Return (phrase, best_score) pairs for glyphs that match >= threshold in any strip.

    Sorted by best_score descending so the most confidently-matched glyphs come
    first — useful for ranking candidates in the UI.

    Pass the full (unfiltered) word_glyphs list so already-blacklisted phrases
    remain visible in the UI for potential un-blacklisting.

    line_strips: uint8 binarized line crops (GLYPH_HEIGHT tall), same arrays
                 that go into ocr_line() — no re-binarization needed.
    """
    best_scores: dict[str, float] = {}
    for phrase, padded, _lp, _rp in word_glyphs:
        _ph, pw = padded.shape
        phrase_best = 0.0
        for strip in line_strips:
            if strip.shape[1] < pw:
                continue
            line_f = strip.astype(np.float32) / 255.0
            scores = cv2.matchTemplate(line_f, padded, cv2.TM_CCOEFF_NORMED)[0]
            if scores.size > 0:
                phrase_best = max(phrase_best, float(scores.max()))
        if phrase_best >= threshold:
            best_scores[phrase] = phrase_best
    return sorted(best_scores.items(), key=lambda kv: -kv[1])


def prepare_glyphs(glyph_meta: Path = GLYPH_META,
                   glyph_dir: Path  = GLYPH_DIR) -> list[tuple[str, np.ndarray]]:
    """Load character glyphs and add per-character padding for template matching.

    All glyphs (single characters and ligatures) get uniform (1, 1) padding.
    The '1' digit has an extra black column baked into its PNG so that space
    detection around it works correctly without code special-casing.

    The padding is all-zero (black), matching the empty space between glyphs
    in the binarized line strip.

    Note: ligature PNGs (lig_rt.png etc.) are loaded directly from glyphs.json
    rather than being built in code. This means the source of truth is the font
    template directory, not this file.
    """
    raw_glyphs = load_glyphs(glyph_meta, glyph_dir)

    result = []
    for char, img_f in raw_glyphs:
        padded = np.pad(img_f, ((0, 0), (1, 1)))
        result.append((char, padded))

    return result


# ===========================================================================
# Background removal and binarization
# ===========================================================================

def load_bg_template(path: Path = BG_TEMPLATE) -> np.ndarray | None:
    """Load the background template image (BGR). Returns None if not found."""
    return cv2.imread(str(path))


def remove_background(frame: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """Zero out pixels that closely match the static background.

    The background template captures the UI chrome (borders, icons, gradients)
    that appears identically in every frame. Subtracting it leaves only the
    text pixels, which makes binarization much cleaner — we no longer need
    to worry about the gradient behind the log area confusing the threshold.

    Any pixel whose maximum per-channel difference from the background is
    within BG_DIFF_THRESHOLD is considered background and set to black.
    """
    h = min(frame.shape[0], bg.shape[0])
    w = min(frame.shape[1], bg.shape[1])
    diff = np.abs(frame[:h, :w].astype(np.int16) - bg[:h, :w].astype(np.int16))
    mask = np.max(diff, axis=2) <= BG_DIFF_THRESHOLD
    cleaned = frame.copy()
    cleaned[:h, :w][mask] = 0
    return cleaned


def binarize_white(frame: np.ndarray) -> np.ndarray:
    """Convert a frame/crop to black-and-white for white text matching.

    Simple grayscale threshold: pixels above BRIGHTNESS_THRESHOLD → white,
    everything else → black. Works well after background subtraction because
    the remaining bright pixels are almost exclusively text.
    """
    if len(frame.shape) == 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame
    _, bw = cv2.threshold(gray, BRIGHTNESS_THRESHOLD, 255, cv2.THRESH_BINARY)
    return bw


def binarize_colored(frame: np.ndarray) -> np.ndarray:
    """Convert a frame/crop to black-and-white for coloured text matching.

    Tibia shows damage numbers and certain messages in green or yellow rather
    than white. These colours have high saturation: one channel is bright while
    the others are muted. The background is a neutral gray (~70, 70, 70 in BGR).

    Strategy: zero out any pixel where ALL three channels are below 120
    (kills the gray background and dark noise), then apply a low threshold
    on the remaining grayscale image to catch the bright channel.
    """
    if len(frame.shape) != 3:
        return binarize_white(frame)
    mask = np.all(frame < 120, axis=2)
    cleaned = frame.copy()
    cleaned[mask] = 0
    gray = cv2.cvtColor(cleaned, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, 30, 255, cv2.THRESH_BINARY)
    return bw


def detect_lines(bw: np.ndarray) -> list[int]:
    """Find the y-coordinates of text lines in a binarized crop.

    We scan only the leftmost 30 columns because that region always contains
    the timestamp (e.g. '14:32'). A row with ≥ 5 bright pixels in that zone
    is treated as the start of a text line; we then jump forward by
    GAME_LINE_STRIDE to avoid double-counting within the same line.

    The returned y-values point to the top of each 11-px tall line strip.
    We subtract 2 to capture the top of the glyph even if the timestamp
    starts one or two rows early (ascenders in some letters).
    """
    row_sums = np.sum(bw[:, :30], axis=1) // 255
    h = bw.shape[0]
    lines = []
    y = 0
    while y < h:
        if row_sums[y] >= 5:
            lines.append(max(0, y - 2))
            y += GAME_LINE_STRIDE
        else:
            y += 1
    return lines


# ===========================================================================
# Per-line helpers
# ===========================================================================

def is_continuation_line(bw_line: np.ndarray) -> bool:
    """Return True if this line is a message continuation (indented text).

    In Tibia, long messages wrap to a second line that is indented — the
    timestamp area (first ~12 columns) is empty. We check whether fewer than
    3% of the 132 pixels (12 cols × 11 rows) in that region are lit.

    This is more reliable than checking first_x > some threshold, because it
    looks at the raw pixel content rather than depending on a successful glyph
    match in the timestamp zone.
    """
    region = bw_line[:, :CONTINUATION_COLS]
    lit_count = int(np.count_nonzero(region))
    limit = int(CONTINUATION_COLS * GLYPH_HEIGHT * CONTINUATION_THRESHOLD)
    return lit_count < limit


def find_line_end(line_strip: np.ndarray) -> int:
    """Find where the text content of a line ends.

    We slide a window of LINE_END_WINDOW columns and look for the first
    position where all columns in the window are completely empty (sum == 0).
    This is the end of the message; everything to the right is just padding
    or the edge of the crop.

    We start the scan at LINE_END_START (= 60 px) to skip the timestamp,
    which always occupies roughly the first 50–60 columns.

    Returns the x-coordinate of the window's start (i.e. the first empty col).
    If no such window is found, returns the full line width (no trimming).

    Clipping the line to x_end + 3 before template matching significantly
    reduces the number of false positives from the empty right-hand region.
    """
    col_sums = np.sum(line_strip, axis=0)
    line_w = line_strip.shape[1]
    for x in range(LINE_END_START, line_w - LINE_END_WINDOW + 1):
        if np.all(col_sums[x : x + LINE_END_WINDOW] == 0):
            return x
    return line_w   # fallback: no empty window found, use full width


# ===========================================================================
# Core OCR
# ===========================================================================

def ocr_line(
    bw_line: np.ndarray,
    glyphs: list[tuple[str, np.ndarray]],
    word_glyphs: list[tuple[str, np.ndarray, int, int]] | None = None,
) -> tuple[str, int]:
    """OCR a single 11-pixel-tall line strip.

    Parameters
    ----------
    bw_line    : uint8 grayscale image, height == GLYPH_HEIGHT (11 px).
    glyphs     : output of prepare_glyphs() — padded character images.
    word_glyphs: output of load_word_glyphs() / load_spell_glyphs()
                 — unpadded phrase images with (left_pad, right_pad).

    Returns
    -------
    (text, first_x) where text is the decoded string and first_x is the
    x-coordinate (in the original line_strip) of the first matched token.
    Returns ("", -1) if nothing was matched.

    Algorithm overview
    ------------------
    Step 1 — Trim
        Find the first continuous 25-column empty region after x=60 and clip
        the line there (leaving 3 trailing black columns). This prevents the
        right half of the crop from generating spurious low-score hits.

    Step 2 — Word/phrase matching
        Try every phrase glyph with its specified padding. Collect all hits
        above WORD_MATCH_THRESHOLD. Group hits by their (padded) start x-value
        and pick the best candidate per x: highest score wins, ties broken by
        longest phrase. Then sweep left-to-right to resolve overlaps.

    Step 3 — Character matching
        Try every character glyph (already padded). Collect ALL hits above
        MATCH_THRESHOLD from every character. Sort the combined list by score
        descending, then greedily pick non-overlapping candidates — highest-
        confidence matches first. A slightly wrong letter beats a space, so the
        threshold is intentionally permissive relative to word glyphs.

    Step 4 — Space insertion
        Merge word and character tokens, sort by x. Insert a ' ' token wherever
        the gap between two adjacent tokens is ≥ MIN_SPACE_GAP (4 px).
    """
    line_h, line_w = bw_line.shape
    if line_h < GLYPH_HEIGHT:
        return "", -1

    # ------------------------------------------------------------------
    # Step 1: Trim the line to its content extent.
    # ------------------------------------------------------------------
    x_end = find_line_end(bw_line)
    # Keep 3 black columns at the end so templates near the right edge have
    # enough context and don't get clipped by the template matching bounds.
    bw_line = bw_line[:, : x_end + 3]
    line_f  = bw_line.astype(np.float32) / 255.0
    _, line_w = bw_line.shape   # update width after clipping

    # ------------------------------------------------------------------
    # Step 2: Word / phrase glyph matching.
    # ------------------------------------------------------------------
    # We store raw hits as (phrase, x_start, x_end_excl, score).
    # x_start and x_end_excl are in terms of actual text pixels (padding
    # excluded), so they represent the real pixel extent of the matched phrase.
    word_hits: list[tuple[str, int, int, float]] = []

    if word_glyphs:
        for phrase, padded, left_pad, right_pad in word_glyphs:
            ph, pw = padded.shape
            if pw > line_w or ph > line_h:
                continue

            # matchTemplate returns a 1×(line_w - pw + 1) array; [0] gives
            # the 1D score vector indexed by left edge of the padded template.
            scores = cv2.matchTemplate(line_f, padded, cv2.TM_CCOEFF_NORMED)[0]

            for p in np.where(scores >= WORD_MATCH_THRESHOLD)[0]:
                p = int(p)
                # Convert from padded-anchor position to text-pixel positions.
                x_start = p + left_pad
                x_stop  = p + pw - right_pad
                word_hits.append((phrase, x_start, x_stop, float(scores[p])))

    # Group hits by their text-start x-value and pick the best candidate.
    # Within each group:
    #   - Keep the highest-scoring option.
    #   - If multiple options are within WORD_TIE_MARGIN of the best score,
    #     pick the longest phrase (it's more specific and therefore more useful).
    word_by_x: dict[int, list[tuple[str, int, int, float]]] = defaultdict(list)
    for hit in word_hits:
        word_by_x[hit[1]].append(hit)

    word_best: list[tuple[str, int, int, float]] = []
    for xs, opts in word_by_x.items():
        max_score = max(o[3] for o in opts)
        close = [o for o in opts if o[3] >= max_score - WORD_TIE_MARGIN]
        # Among equally good options, prefer the longest phrase.
        best = max(close, key=lambda o: o[2] - o[1])
        word_best.append(best)

    # Resolve overlapping word hits: sweep left-to-right, skip any hit whose
    # start falls before the end of the previously accepted hit.
    word_best.sort(key=lambda o: o[1])
    word_selected: list[tuple[int, int, str]] = []   # (x_start, x_end, phrase)
    occupied_until = -1
    for phrase, xs, xe, _ in word_best:
        if xs < occupied_until:
            continue
        word_selected.append((xs, xe, phrase))
        occupied_until = xe

    # ------------------------------------------------------------------
    # Step 3: Single-character glyph matching.
    # ------------------------------------------------------------------
    # Strategy: for each glyph, collect hits above threshold. Group all hits
    # by their x_start position and keep only the highest-scoring candidate
    # at each x. Then sweep left-to-right with occupied_until to resolve
    # overlaps between different x positions.
    #
    # This is O(n_glyphs × line_width) for matching plus O(hits log hits) for
    # the sweep — much faster than sorting all hits globally and doing an O(n²)
    # overlap check for each.
    #
    # Word-glyph occupied ranges are pre-checked per hit so character matching
    # never even considers positions already claimed by a word glyph.
    word_occupied = [(xs, xe) for xs, xe, _ in word_selected]

    # Slice the message zone once as a view (no copy). Glyphs that cannot
    # appear in the timestamp (letters, symbols, ligatures) are only matched
    # here, saving a matchTemplate pass over the first LINE_END_START columns.
    msg_strip = line_f[:, LINE_END_START:]
    msg_w = msg_strip.shape[1]

    # best_at_x[x_start] = (char, x_start, x_end, score)
    best_at_x: dict[int, tuple[str, int, int, float]] = {}

    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gh > line_h:
            continue

        # Timestamp zone (digits and ':') → match the full line.
        # All other glyphs → match only the message zone and offset positions.
        if char in TIMESTAMP_CHARS:
            if gw > line_w:
                continue
            scores = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)[0]
            offset = 0
        else:
            if gw > msg_w:
                continue
            scores = cv2.matchTemplate(msg_strip, glyph_f, cv2.TM_CCOEFF_NORMED)[0]
            offset = LINE_END_START

        for p in np.where(scores >= MATCH_THRESHOLD)[0]:
            p = int(p)
            xs = p + 1 + offset      # skip left pad, apply zone offset
            xe = p + gw - 1 + offset
            score = float(scores[p])

            # Skip positions already claimed by a word glyph.
            if any(xs < oe and xe >= ox for ox, oe in word_occupied):
                continue

            # Keep the best-scoring candidate at each x_start.
            if xs not in best_at_x or score > best_at_x[xs][3]:
                best_at_x[xs] = (char, xs, xe, score)

    # Score-based greedy: pick highest-scoring candidate first, skip anything
    # that overlaps an already-accepted token.  This prevents a lower-scoring
    # character (e.g. '1' at 0.89) from blocking a perfect match (e.g. 'L' at
    # 1.00) just because its x_start happens to land 1-2 px to the left.
    char_selected: list[tuple[int, int, str]] = []
    accepted: list[tuple[int, int]] = []   # (xs, xe) of accepted tokens
    for char, xs, xe, _ in sorted(best_at_x.values(), key=lambda t: -t[3]):
        if any(xs < oe and xe >= ox for ox, oe in accepted):
            continue
        char_selected.append((xs, xe, char))
        accepted.append((xs, xe))
    char_selected.sort(key=lambda t: t[0])  # restore left-to-right order for text assembly

    # ------------------------------------------------------------------
    # Step 4: Merge, insert spaces, build final string.
    # ------------------------------------------------------------------
    all_tokens = sorted(word_selected + char_selected, key=lambda t: t[0])

    if not all_tokens:
        return "", -1

    parts: list[str] = []
    for i, (xs, xe, text) in enumerate(all_tokens):
        if i > 0:
            prev_xe = all_tokens[i - 1][1]
            # A gap of MIN_SPACE_GAP or more between the end of the previous
            # token and the start of this one means there's a word space.
            if xs - prev_xe >= MIN_SPACE_GAP:
                parts.append(" ")
        parts.append(text)

    first_x = all_tokens[0][0]
    result = "".join(parts)
    for wrong, right in _MERGED_WORD_FIXES.items():
        result = result.replace(wrong, right)
    return result, first_x


def _ocr_line_raw_tokens(
    bw_line: np.ndarray,
    glyphs: list[tuple[str, np.ndarray]],
) -> list[tuple[int, int, str, float]]:
    """Character-only OCR returning per-token scores.

    Used by learn_word_glyphs.py to find "perfect runs" — consecutive
    characters all scoring ≥ PERFECT_SCORE_THRESHOLD — which are good
    candidates for promotion to word glyphs.

    Returns a list of (x_start, x_end, char, score) sorted by x_start,
    with overlaps already resolved (same greedy logic as ocr_line Step 3).
    """
    line_h, line_w = bw_line.shape
    if line_h < GLYPH_HEIGHT:
        return []

    x_end = find_line_end(bw_line)
    bw_line = bw_line[:, : x_end + 3]
    line_f  = bw_line.astype(np.float32) / 255.0
    _, line_w = bw_line.shape

    best_at_x: dict[int, tuple[str, int, int, float]] = {}

    for char, glyph_f in glyphs:
        gh, gw = glyph_f.shape
        if gw > line_w or gh > line_h:
            continue
        scores = cv2.matchTemplate(line_f, glyph_f, cv2.TM_CCOEFF_NORMED)[0]
        for p in np.where(scores >= MATCH_THRESHOLD)[0]:
            p = int(p)
            xs = p + 1
            xe = p + gw - 1
            score = float(scores[p])
            if xs not in best_at_x or score > best_at_x[xs][3]:
                best_at_x[xs] = (char, xs, xe, score)

    selected: list[tuple[int, int, str, float]] = []
    occupied_until = -1
    for xs in sorted(best_at_x):
        char, xs, xe, score = best_at_x[xs]
        if xs < occupied_until:
            continue
        selected.append((xs, xe, char, score))
        occupied_until = xe

    return selected


def ocr_crop(
    frame: np.ndarray,
    glyphs: list[tuple[str, np.ndarray]],
    bg: np.ndarray | None = None,
    word_glyphs: list[tuple[str, np.ndarray, int, int]] | None = None,
) -> list[tuple[str, int, bool]]:
    """OCR a full BGR frame crop.

    Parameters
    ----------
    frame      : BGR image of the log region (e.g. the server_log crop).
    glyphs     : output of prepare_glyphs().
    bg         : background template (BGR). If provided, subtracted first.
    word_glyphs: output of load_word_glyphs() — optional phrase-level matches.

    Returns
    -------
    List of (text, first_x, is_continuation) tuples, one per non-empty line.
    is_continuation is True if the line has no text in the first 12 columns,
    meaning it is a wrapped continuation of the previous message.

    Background handling
    -------------------
    When a per-video background template is available (scanned once during
    calibration), we subtract it before binarizing. This removes the static
    UI chrome so cleanly that a single white-text binarization pass suffices
    for both white text and coloured text (green/yellow damage numbers).

    Without a background template we fall back to two binarization passes:
    one for white text, one for coloured text. The longer result wins.
    """
    if bg is not None:
        frame = remove_background(frame, bg)
        bw = binarize_white(frame)
        lines_y = detect_lines(bw)
        results = []
        for y in lines_y:
            y_end = min(y + GAME_LINE_STRIDE, bw.shape[0])
            line_strip = bw[y:y_end, :]
            is_cont = is_continuation_line(line_strip)
            text, first_x = ocr_line(line_strip, glyphs, word_glyphs)
            if text.strip():
                results.append((text, first_x, is_cont))
        return results

    # No background template: two-pass white + coloured binarization.
    bw_white = binarize_white(frame)
    bw_color = binarize_colored(frame)
    lines_y  = detect_lines(bw_white)
    results  = []
    for y in lines_y:
        y_end  = min(y + GAME_LINE_STRIDE, bw_white.shape[0])
        line_w = bw_white[y:y_end, :]
        line_c = bw_color[y:y_end, :]
        # Continuation detection is done on the white pass (colour pass can
        # have a small number of stray pixels from bright UI elements).
        is_cont = is_continuation_line(line_w)
        text_w, first_x_w = ocr_line(line_w, glyphs, word_glyphs)
        text_c, first_x_c = ocr_line(line_c, glyphs, word_glyphs)
        # Prefer whichever pass produced more text.
        text, first_x = (text_w, first_x_w) if len(text_w) >= len(text_c) else (text_c, first_x_c)
        if text.strip():
            results.append((text, first_x, is_cont))
    return results
