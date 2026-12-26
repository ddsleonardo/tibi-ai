"""Region auto-detection, exercised on synthetic frames.

The frames here are the chat layout reduced to what `auto_detect` keys on: a
2px top border, the vertical border columns, each window's scrollbar divider,
rows of "text", and the two rules that bracket the input box at the bottom.
"""

from __future__ import annotations

import numpy as np
import pytest

from tibiai.pipeline import calibrate

FH, FW = 600, 800
TOP_BORDER  = 300          # 2px rule at rows 300-301; y_top lands on 304
X_LEFT, X_SEP, X_RIGHT = 100, 300, 700
SCROLLBAR_W = 12           # divider to window border, as measured in real footage
X_LC_BAR    = X_SEP   - SCROLLBAR_W   # Local Chat's text/scrollbar divider
X_SL_BAR    = X_RIGHT - SCROLLBAR_W   # Server Log's text/scrollbar divider
INPUT_RULE  = 560          # separator between the text area and the input box
PANEL_RULE  = 580          # panel bottom border


def _frame(
    *, input_box: bool = True, panel_border: bool = True, scrollbars: bool = True
) -> np.ndarray:
    """A BGR frame carrying the chat chrome and nothing else."""
    f = np.zeros((FH, FW, 3), np.uint8)
    y_top = TOP_BORDER + 3

    f[TOP_BORDER : TOP_BORDER + 2, :] = 255              # 2px chat top border
    borders = [X_LEFT, X_SEP, X_SEP + 1, X_RIGHT]
    if scrollbars:
        borders += [X_LC_BAR, X_SL_BAR]
    for x in borders:
        f[y_top:FH, x] = 255

    # Text: 40% of each window's own interior, the densest a real row gets.
    lc_end = (X_LC_BAR if scrollbars else X_SEP) - X_LEFT
    sl_end = (X_SL_BAR if scrollbars else X_RIGHT) - X_SEP
    for y in range(y_top + 60, INPUT_RULE - 20, calibrate.GAME_LINE_STRIDE):
        f[y : y + 8, X_LEFT + 1 : X_LEFT + 1 + int(0.40 * lc_end)] = 255
        f[y : y + 8, X_SEP  + 2 : X_SEP  + 2 + int(0.40 * sl_end)] = 255

    if input_box:
        f[INPUT_RULE, X_LEFT : X_RIGHT + 1] = 255
    if panel_border:
        f[PANEL_RULE, X_LEFT : X_RIGHT + 1] = 255
    return f


def _bottom(frame: np.ndarray) -> int | None:
    return calibrate._find_text_area_bottom(
        calibrate._binarize(frame), X_LEFT + 1, X_SL_BAR, TOP_BORDER + 3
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
    """The crop stops on the rule above the input box, keeping the rule row.

    That row lands in the last line's gap, never in a glyph band, and gives
    tighten_to_lines a whole stride to close on.
    """
    regions = calibrate.auto_detect(_frame())
    assert set(regions) == {"local_chat", "server_log"}
    for r in regions.values():
        assert r["y"] + r["h"] == INPUT_RULE + 1
        assert r["y"] + r["h"] < PANEL_RULE          # input box still excluded
    assert regions["server_log"]["w"] > regions["local_chat"]["w"]


def test_regions_stop_at_their_own_scrollbar():
    """Each window's crop ends at its scrollbar divider, not at its border."""
    r = calibrate.auto_detect(_frame())
    lc, sl = r["local_chat"], r["server_log"]
    assert lc["x"] + lc["w"] == X_LC_BAR - 1
    assert sl["x"] + sl["w"] == X_SL_BAR - 1
    # The gap left between the two windows spans the whole scrollbar, not the
    # 1px the border-to-border reading used to give.
    assert sl["x"] - (lc["x"] + lc["w"]) > SCROLLBAR_W


def test_auto_detect_keeps_the_bottom_inside_the_frame():
    """The spare row cannot push the crop past the last row of the frame."""
    f = _frame(panel_border=False)
    f[FH - 1, X_LEFT : X_RIGHT + 1] = 255      # rule on the very last row
    for r in calibrate.auto_detect(f).values():
        assert r["y"] + r["h"] <= FH


def test_regions_fall_back_to_borders_without_scrollbars():
    """A window with nothing to scroll has no divider; the border is the edge."""
    r = calibrate.auto_detect(_frame(scrollbars=False))
    lc, sl = r["local_chat"], r["server_log"]
    assert lc["x"] + lc["w"] == X_SEP - 1
    assert sl["x"] + sl["w"] == X_RIGHT - 1


def test_auto_detect_needs_a_top_border():
    with pytest.raises(ValueError, match="horizontal chat top border"):
        calibrate.auto_detect(np.zeros((FH, FW, 3), np.uint8))


# ---------------------------------------------------------------------------
# Unattended calibration
# ---------------------------------------------------------------------------

REGIONS = {"local_chat": {"x": 1, "y": 2, "w": 3, "h": 4}}


@pytest.fixture
def detections(monkeypatch):
    """Feed auto_detect_video one canned result per sampled frame."""
    def _set(*results):
        it = iter(results)
        monkeypatch.setattr(calibrate, "extract_frame", lambda video, fraction: None)
        monkeypatch.setattr(calibrate, "find_chat_regions", lambda frame: next(it))
    return _set


def test_auto_tolerates_one_unreadable_frame(detections):
    detections(REGIONS, None, REGIONS)
    assert calibrate.auto_detect_video("v.mp4") == REGIONS


def test_auto_refuses_a_single_sighting(detections):
    detections(None, None, REGIONS)
    with pytest.raises(ValueError, match="only 1 of 3"):
        calibrate.auto_detect_video("v.mp4")


def test_auto_refuses_a_layout_that_moves(detections):
    moved = {"local_chat": {**REGIONS["local_chat"], "w": 9}}
    detections(REGIONS, REGIONS, moved)
    with pytest.raises(ValueError, match="move or resize"):
        calibrate.auto_detect_video("v.mp4")


def test_an_interrupted_auto_run_does_not_look_calibrated(monkeypatch, tmp_path):
    cal_path = tmp_path / "hunt" / "_calibration" / "calibration.json"
    monkeypatch.setattr(calibrate, "auto_detect_video", lambda video: REGIONS)

    def fail(*_):
        raise RuntimeError("scan died")

    monkeypatch.setattr(calibrate, "post_calibration", fail)
    with pytest.raises(RuntimeError):
        calibrate.calibrate_auto("v.mp4", cal_path)
    assert not cal_path.exists()

    monkeypatch.setattr(calibrate, "post_calibration", lambda *_: None)
    calibrate.calibrate_auto("v.mp4", cal_path)
    assert cal_path.exists()
    assert not cal_path.parent.with_name("_calibration.partial").exists()


def test_leftover_text_in_a_plate_is_counted(render_line):
    plate = np.zeros((1 + 3 * calibrate.GAME_LINE_STRIDE, 400, 3), np.uint8)
    assert calibrate.count_text_lines(plate) == 0
    line = render_line("23:24:07 You gained 52 mana.")
    y = 1 + calibrate.GAME_LINE_STRIDE
    plate[y : y + line.shape[0], : line.shape[1]] = line[:, :, None]
    assert calibrate.count_text_lines(plate) == 1


# ---------------------------------------------------------------------------
# Line tightening
# ---------------------------------------------------------------------------

STRIDE   = calibrate.GAME_LINE_STRIDE
GLYPH    = calibrate.GLYPH_HEIGHT
REGION_Y = 100


def _text_frame(height: int) -> np.ndarray:
    """A frame of text rows: GLYPH lit rows then a 2px gap, on a STRIDE cadence.

    The first glyph row sits at crop row 2, so phase detection lands on 2 and
    tightening skips one row to put lines on phase 1.
    """
    f = np.zeros((REGION_Y + height, 200, 3), np.uint8)
    for y in range(2, height):
        if (y - 2) % STRIDE < GLYPH:
            f[REGION_Y + y, 10:120] = 255
    return f


def _tighten(height: int):
    region = {"x": 0, "y": REGION_Y, "w": 200, "h": height}
    return calibrate.tighten_to_lines(region, _text_frame(height))


def _harvester_lines(tightened: dict) -> list[int]:
    """The line map frame_harvesting.build_line_map would derive from the crop."""
    h = tightened["h"]
    return [y for y in range(h)
            if y % STRIDE == tightened["line_start_phase"] and y + GLYPH <= h]


def test_tightening_keeps_a_last_line_whose_glyphs_fit():
    """A region ending right after the glyphs still yields that line.

    Flooring to whole strides would drop it, and it is the newest line — the
    one frames_differ watches — so losing it delays every update by a line.
    """
    n = 5
    tightened, line_ys = _tighten(STRIDE * n)   # room for n glyph rows, not n strides
    assert len(line_ys) == n
    assert tightened["h"] == STRIDE * n - 1     # short by the trailing gap row only
    assert line_ys[-1] + GLYPH <= tightened["h"]


def test_tightened_crop_never_exceeds_the_region():
    for height in range(STRIDE * 3, STRIDE * 5):
        tightened, _ = _tighten(height)
        assert tightened["y"] + tightened["h"] <= REGION_Y + height


def test_tightening_agrees_with_the_harvester_line_map():
    """calibrate and frame_harvesting must derive the same lines from a crop."""
    for height in range(STRIDE * 3, STRIDE * 6):
        tightened, line_ys = _tighten(height)
        assert _harvester_lines(tightened) == line_ys, f"disagreed at h={height}"


def test_snapping_to_the_border_stacks_lines_up_from_the_bottom_rule():
    region = {"x": 5, "y": 893, "w": 10, "h": 523}      # as measured at 1440p
    snapped, line_ys = calibrate.snap_to_border(region)
    assert (snapped["y"], snapped["h"]) == (896, 520)
    assert snapped["y"] + snapped["h"] == region["y"] + region["h"]
    assert _harvester_lines(snapped) == line_ys


def test_a_full_stride_of_slack_is_left_on_whole_strides():
    """With room to spare the height stays an exact multiple, as before."""
    tightened, line_ys = _tighten(STRIDE * 5 + 1)
    assert tightened["h"] == STRIDE * len(line_ys)
