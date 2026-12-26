"""
windows.py — Find the game client's own windows in a frame, from their borders.

Two kinds of window are located:

  * Sidebar panels (Skills, Imbuements, Hunt Analyser, every open backpack ...).
    Each title bar ends in the same close button, and everything else sits at a
    fixed offset from it, so one template match per panel gives the geometry.
    The title is read with the chat-font glyphs — it is the same font.
  * The two chat panes. Each is framed by a top and a bottom rule spanning the
    same columns, which no other part of the interface does side by side.

The client never scales its chrome, so these offsets hold at any resolution as
long as the recording itself was not rescaled.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np

from tibiai.core.ocr import BRIGHTNESS_THRESHOLD, GLYPH_HEIGHT, prepare_glyphs
from tibiai.core.proficiency import BAND_VPAD, _ocr_band
from tibiai.paths import CLOSE_BUTTON

# --- Sidebar panels: offsets from the close-button match, in px -------------
CLOSE_MATCH_THRESHOLD = 0.90   # real buttons score >= 0.99
PANEL_LEFT   = 161             # panel's left edge is this far left of the match
PANEL_WIDTH  = 175
PANEL_TOP    = 2               # the 2px top border sits just above the button
TITLE_LEFT   = 19              # title text starts here, right of the panel icon
TITLE_BAR_H  = 16
BUTTON_W     = 11
BUTTON_STEPS = (12, 28, 40, 52)   # the optional buttons left of the close button
BORDER_GAP   = 4               # a panel's bottom rule to the next top border
PANEL_LIT    = 100             # border and title pixels; the stone is ~60
RULE_FILL    = 0.90            # fraction of a rule that must be lit

# --- Chat panes -------------------------------------------------------------
MIN_PANE_WIDTH  = 150
MIN_PANE_HEIGHT = 100
RULE_GAP        = 7            # px between the panes' bottom rules; exact, so a
                               # rescaled recording is not mistaken for a native one
RULE_INSET      = 2            # the left border sits this far left of the rule
SCROLLBAR_W     = 12           # pane's right border to its scrollbar divider


@dataclass
class Window:
    """A panel's outer rectangle and the title on its title bar."""

    title: str
    x: int
    y: int
    w: int
    h: int

    def as_dict(self) -> dict:
        return asdict(self)


def _gray(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame


# ── Sidebar panels ─────────────────────────────────────────────────────────────

def _find_close_buttons(gray: np.ndarray) -> list[tuple[int, int]]:
    """Return the (x, y) of every panel close button, column by column."""
    button = cv2.imread(str(CLOSE_BUTTON), cv2.IMREAD_GRAYSCALE)
    if button is None:
        raise FileNotFoundError(f"missing template: {CLOSE_BUTTON}")
    scores = cv2.matchTemplate(gray, button, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(scores >= CLOSE_MATCH_THRESHOLD)
    found: list[tuple[int, int]] = []
    for x, y in sorted(zip(xs.tolist(), ys.tolist(), strict=True),
                       key=lambda p: -scores[p[1], p[0]]):
        if all(abs(x - fx) > 5 or abs(y - fy) > 5 for fx, fy in found):
            found.append((x, y))
    return sorted(found)


def _read_title(gray: np.ndarray, x0: int, cx: int, cy: int, glyphs) -> str:
    """Read the text between the panel icon and the leftmost title-bar button."""
    x_end = cx
    for step in BUTTON_STEPS:
        # Every button has a lit top edge on the match's first row.
        if (gray[cy, cx - step : cx - step + BUTTON_W] > PANEL_LIT).mean() < RULE_FILL:
            continue
        x_end = cx - step
    strip = gray[cy + 1 : cy + 1 + GLYPH_HEIGHT, x0 + TITLE_LEFT : x_end - 1]
    bw = np.where(strip > PANEL_LIT, 255, 0).astype(np.uint8)
    bw = np.pad(bw, ((BAND_VPAD, BAND_VPAD), (2, 2)))
    # No word glyphs: they are chat vocabulary and claim parts of panel titles
    # ("Supply" reads as "Suonly").
    return _ocr_band(bw, BAND_VPAD, BAND_VPAD + GLYPH_HEIGHT, glyphs, [])


def _panel_bottom(lit: np.ndarray, x0: int, y0: int) -> int:
    """Return the row of the panel's bottom rule.

    A list inside a panel may draw full-width separators too. Only the panel's
    own rule is followed, BORDER_GAP rows down, by the 2px edge-to-edge border of
    whatever comes next — another panel or the empty sidebar.
    """
    x1 = x0 + PANEL_WIDTH
    inner = lit[:, x0 + 16 : x1 - 5].mean(axis=1) >= RULE_FILL
    outer = lit[:, x0 : x1 - 1].mean(axis=1) >= RULE_FILL
    for y in range(y0 + TITLE_BAR_H - 1, len(lit) - BORDER_GAP - 1):
        if inner[y] and outer[y + BORDER_GAP] and outer[y + BORDER_GAP + 1]:
            return y
    return len(lit) - 1


def find_panels(frame: np.ndarray) -> list[Window]:
    """Return every sidebar panel, ordered by column and then top to bottom.

    A title too long for its bar comes back the way the client draws it, cut
    short with "...".
    """
    gray   = _gray(frame)
    lit    = gray > PANEL_LIT
    glyphs = prepare_glyphs()
    panels = []
    for cx, cy in _find_close_buttons(gray):
        x0, y0 = cx - PANEL_LEFT, cy - PANEL_TOP
        if x0 < 0 or y0 < 0:
            continue
        bottom = _panel_bottom(lit, x0, y0)
        panels.append(Window(_read_title(gray, x0, cx, cy, glyphs),
                             x0, y0, PANEL_WIDTH, bottom - y0 + 1))
    return panels


# ── Chat panes ─────────────────────────────────────────────────────────────────

def _runs(row: np.ndarray, min_len: int) -> list[tuple[int, int]]:
    """Return the inclusive (start, end) of every lit run of at least min_len."""
    edges  = np.diff(np.r_[0, row.astype(np.int8), 0])
    starts = np.where(edges == 1)[0]
    ends   = np.where(edges == -1)[0] - 1
    return [(int(a), int(b)) for a, b in zip(starts, ends, strict=True)
            if b - a + 1 >= min_len]


def _lit_column(body: np.ndarray, x: int, slack: int = 1) -> int | None:
    """Return the column within `slack` of x that is lit top to bottom, if any."""
    x0   = max(0, x - slack)
    fill = body[:, x0 : x + slack + 1].mean(axis=0)
    return x0 + int(fill.argmax()) if fill.size and fill.max() >= RULE_FILL else None


def _pane_columns(body: np.ndarray, rule: tuple[int, int]) -> tuple[int, int] | None:
    """Return a pane's (left border, scrollbar divider) from its bottom rule."""
    left  = _lit_column(body, rule[0] - RULE_INSET)
    right = _lit_column(body, rule[1])
    if left is None or right is None:
        return None
    # A pane with nothing to scroll yet draws no divider, but will once it fills.
    divider = _lit_column(body, rule[1] - SCROLLBAR_W)
    return left, rule[1] - SCROLLBAR_W if divider is None else divider


def find_chat_regions(frame: np.ndarray) -> dict | None:
    """Return the text area of both chat panes, or None if they are not found.

    The left pane is Local Chat and the right one Server Log. Each region spans
    from the pixel after the pane's left border up to its scrollbar divider,
    and from the row after the top rule through the bottom rule. That last row
    falls in the final line's gap, and keeps the crop on whole line strides.
    """
    lit = _gray(frame) > BRIGHTNESS_THRESHOLD
    fh  = lit.shape[0]
    for y_bottom in range(fh - 1, fh // 2, -1):
        rules = _runs(lit[y_bottom], MIN_PANE_WIDTH)
        for lc, sl in zip(rules, rules[1:], strict=False):
            if sl[0] - lc[1] != RULE_GAP:
                continue
            # Lowest row lit across both panes: text never gets close to that.
            above = lit[: y_bottom - MIN_PANE_HEIGHT]
            full  = np.minimum(above[:, lc[0] : lc[1] + 1].mean(axis=1),
                               above[:, sl[0] : sl[1] + 1].mean(axis=1)) >= RULE_FILL
            if not full.any():
                continue
            y_top = int(np.where(full)[0][-1])
            body  = lit[y_top + 1 : y_bottom]
            panes = [_pane_columns(body, rule) for rule in (lc, sl)]
            if None in panes:
                continue
            return {
                name: {"x": left + 1, "y": y_top + 1,
                       "w": divider - left - 1, "h": y_bottom - y_top}
                for name, (left, divider) in zip(("local_chat", "server_log"), panes, strict=True)
            }
    return None


def draw_windows(frame: np.ndarray, panels: list[Window], regions: dict) -> np.ndarray:
    """Return a copy of the frame with every detected window outlined."""
    out = frame.copy()
    for p in panels:
        cv2.rectangle(out, (p.x, p.y), (p.x + p.w - 1, p.y + p.h - 1), (0, 255, 255), 1)
    for r in regions.values():
        cv2.rectangle(out, (r["x"], r["y"]),
                      (r["x"] + r["w"] - 1, r["y"] + r["h"] - 1), (0, 255, 0), 1)
    return out


# ── Game viewport ──────────────────────────────────────────────────────────────

def find_game_view(frame: np.ndarray) -> tuple[int, int, int, int] | None:
    """Return the (x, y, w, h) of the game world, or None if it is not found.

    The view always shows 15x11 tiles, so its bottom border gives the height.
    Only the bottom and right borders are lit; the other two are drawn dark.
    """
    lit    = _gray(frame) > BRIGHTNESS_THRESHOLD
    fh, fw = lit.shape
    for y in range(fh * 3 // 4, fh // 4, -1):
        for a, b in _runs(lit[y], fw // 4):
            w = b - a + 1
            h = round((w - 2) * 11 / 15)
            if h > y or w > fw * 0.7:
                continue
            if _lit_column(lit[y - h : y], b) is not None:
                return a, y - h, w, h
    return None
