"""Telling lost lines from a covered window among full skips."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from tibiai import paths
from tibiai.pipeline import overlap_crops
from tibiai.pipeline.frame_harvesting import LineMap
from tibiai.webui import frame_skips

N_LINES = 20
LINE_YS = [1 + 13 * i for i in range(N_LINES)]


def _screen(first: int, count: int = N_LINES) -> np.ndarray:
    """A chat window showing messages first..first+count, each a unique pattern."""
    bw = np.zeros((LINE_YS[-1] + 11, 200), np.uint8)
    for row, message in enumerate(range(first, first + count), start=N_LINES - count):
        pattern = np.random.default_rng(message).random((11, 200)) > 0.7
        bw[LINE_YS[row] : LINE_YS[row] + 11] = pattern * 255
    return bw


@pytest.mark.parametrize(("before", "after", "kind"), [
    (_screen(0), _screen(50), "lost"),
    (_screen(0), _screen(0, 0), "cleared"),
    (_screen(0, 0), _screen(50, 4), "cleared"),
    (_screen(0), _screen(2), "repeated"),
])
def test_kinds_of_skip(before, after, kind):
    assert frame_skips.compare(before, after, LINE_YS)[0] == kind


def test_lines_are_recognised_around_whatever_covers_the_window():
    after = _screen(2)
    after[: LINE_YS[2]] = 255   # a popup over the top two lines
    kind, repeated = frame_skips.compare(_screen(0), after, LINE_YS)
    assert kind == "repeated"
    assert repeated == list(range(2, 18))   # 18 and 19 are the new messages


def test_a_line_repeated_by_chance_is_still_a_skip():
    after = _screen(50)
    after[LINE_YS[4] : LINE_YS[5]] = _screen(0)[LINE_YS[4] : LINE_YS[5]]
    assert frame_skips.compare(_screen(0), after, LINE_YS) == ("lost", [])


def test_skips_are_listed_per_region_without_the_first_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "OUTPUT_ROOT", tmp_path)
    assert frame_skips.build("hunt.mp4") == []

    frames, crops = tmp_path / "hunt" / "_frames_server_log", tmp_path / "hunt" / "_crops_server_log"
    frames.mkdir(parents=True)
    crops.mkdir()
    (frames / "linemap.json").write_text(json.dumps(
        {"line_ys": LINE_YS, "line_start_phase": 1, "crop_height": LINE_YS[-1] + 11, "crop_width": 200}))
    cv2.imwrite(str(frames / "000010.png"), _screen(0))
    cv2.imwrite(str(frames / "000020.png"), _screen(50))
    entries = [{"frame_number": n, "timestamp": f"00:{n}.00"} for n in (10, 20, 30, 40)]
    (frames / "_manifest.json").write_text(json.dumps(entries))
    (crops / "_manifest.json").write_text(json.dumps([
        {"frame_number": n, "n_new_lines": new, "timestamp": f"00:{n}.00"}
        for n, new in ((10, None), (20, None), (30, 1), (40, None))]))

    [region] = frame_skips.build("hunt.mp4")
    assert region["frames"] == 4
    assert [(s["kind"], s["before"]["frame"], s["after"]["frame"]) for s in region["skips"]] == [
        ("lost", 10, 20), ("unknown", 30, 40)]   # 30 and 40 have no image


def _crop(tmp_path, screens: list[np.ndarray]) -> list[dict]:
    """Run the crop stage over these frames and return its manifest."""
    frames = tmp_path / "_frames_server_log"
    frames.mkdir()
    (frames / "linemap.json").write_text(json.dumps(LineMap(LINE_YS, 1, LINE_YS[-1] + 11, 200).to_dict()))
    manifest = []
    for i, bw in enumerate(screens):
        cv2.imwrite(str(frames / f"{i:06d}.png"), bw)
        manifest.append({"frame_number": i, "timestamp": "", "crop_path": str(frames / f"{i:06d}.png")})
    (frames / "_manifest.json").write_text(json.dumps(manifest))
    return overlap_crops.process_manifests(tmp_path, ["server_log"])["server_log"]


def _covered(bw: np.ndarray, rows: range) -> np.ndarray:
    """Put a game window, with text of its own, over these rows."""
    top, bottom = LINE_YS[rows[0]], LINE_YS[rows[-1]] + 11
    bw = bw.copy()
    bw[top:bottom] = (np.random.default_rng(999).random((bottom - top, bw.shape[1])) > 0.8) * 255
    return bw


def test_a_window_opening_and_closing_over_the_chat_does_not_repeat_lines(tmp_path):
    """Regression: both used to keep every line again, tripling the damage in them."""
    top = range(6)
    out = _crop(tmp_path, [_screen(0), _covered(_screen(1), top), _covered(_screen(2), top), _screen(4)])
    assert [e["n_new_lines"] for e in out] == [None, 1, 1, 2]
    assert out[1]["covered"] and out[-1]["covered"]
    # The crop holds exactly the new messages.
    crop = cv2.imread(out[-1]["crop_path"], cv2.IMREAD_GRAYSCALE)
    assert np.array_equal(crop[1:25], _screen(4)[LINE_YS[18] : LINE_YS[18] + 24])


def test_a_window_closing_with_nothing_new_yields_no_crop(tmp_path):
    out = _crop(tmp_path, [_covered(_screen(0), range(3)), _screen(0)])
    assert [e["frame_number"] for e in out] == [0]


def test_a_real_skip_still_keeps_every_line(tmp_path):
    out = _crop(tmp_path, [_screen(0), _screen(50)])
    assert [e["n_new_lines"] for e in out] == [None, None]
