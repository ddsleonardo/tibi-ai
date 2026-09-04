"""Region auto-detection, exercised on synthetic frames.

The frames here are the chat layout reduced to what `auto_detect` keys on: a
2px top border, three vertical border columns, rows of "text", and the two
rules that bracket the input box at the bottom.
"""

from __future__ import annotations

import numpy as np
import pytest

from tibiai.pipeline import calibrate

FH, FW = 600, 800
TOP_BORDER  = 300          # 2px rule at rows 300-301; y_top lands on 304
X_LEFT, X_SEP, X_RIGHT = 100, 300, 700
INPUT_RULE  = 560          # separator between the text area and the input box
PANEL_RULE  = 580          # panel bottom border


def _frame(*, input_box: bool = True, panel_border: bool = True) -> np.ndarray:
    """A BGR frame carrying the chat chrome and nothing else."""
    f = np.zeros((FH, FW, 3), np.uint8)
    y_top = TOP_BORDER + 3

    f[TOP_BORDER : TOP_BORDER + 2, :] = 255              # 2px chat top border
    for x in (X_LEFT, X_SEP, X_SEP + 1, X_RIGHT):        # vertical borders
        f[y_top:FH, x] = 255

    # Text: 40% of the window width lit, the densest a real row gets.
    for y in range(y_top + 60, INPUT_RULE - 20, calibrate.GAME_LINE_STRIDE):
        f[y : y + 8, X_LEFT + 1 : X_LEFT + 1 + int(0.40 * (X_RIGHT - X_LEFT))] = 255

    if input_box:
        f[INPUT_RULE, X_LEFT : X_RIGHT + 1] = 255
    if panel_border:
        f[PANEL_RULE, X_LEFT : X_RIGHT + 1] = 255
    return f


def _bottom(frame: np.ndarray) -> int | None:
    return calibrate._find_text_area_bottom(
        calibrate._binarize(frame), X_LEFT + 1, X_RIGHT, TOP_BORDER + 3
    )


def test_bottom_stops_above_the_input_box():
    assert _bottom(_frame()) == INPUT_RULE


def test_bottom_falls_back_to_the_panel_border():
    """A window whose input box is off-screen still yields its own border."""
    assert _bottom(_frame(input_box=False)) == PANEL_RULE


def test_bottom_is_undetectable_without_rules():
    assert _bottom(_frame(input_box=False, panel_border=False)) is None


def test_bottom_ignores_a_rule_far_above_the_panel_border():
    """Only a rule within an input box's height of the border counts as one."""
    f = _frame(input_box=False)
    f[PANEL_RULE - calibrate.INPUT_BOX_MAX_HEIGHT - 5, X_LEFT : X_RIGHT + 1] = 255
    assert _bottom(f) == PANEL_RULE


def test_auto_detect_excludes_the_input_box_from_both_regions():
    regions = calibrate.auto_detect(_frame())
    assert set(regions) == {"local_chat", "server_log"}
    for r in regions.values():
        assert r["y"] + r["h"] == INPUT_RULE
    assert regions["server_log"]["w"] > regions["local_chat"]["w"]


def test_auto_detect_needs_a_top_border():
    with pytest.raises(ValueError, match="horizontal chat top border"):
        calibrate.auto_detect(np.zeros((FH, FW, 3), np.uint8))
