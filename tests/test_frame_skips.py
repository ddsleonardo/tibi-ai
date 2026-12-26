"""Telling lost lines from a covered window among full skips."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from tibiai import paths
from tibiai.webui import frame_skips

N_LINES = 10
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
    assert repeated == [2, 3, 4, 5, 6, 7]   # 8 and 9 are the new messages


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
        {"line_ys": LINE_YS, "line_start_phase": 1, "crop_height": 129, "crop_width": 200}))
    cv2.imwrite(str(frames / "000010.png"), _screen(0))
    cv2.imwrite(str(frames / "000020.png"), _screen(50))
    (crops / "_manifest.json").write_text(json.dumps([
        {"frame_number": n, "n_new_lines": new, "timestamp": f"00:{n}.00"}
        for n, new in ((10, None), (20, None), (30, 1), (40, None))]))

    [region] = frame_skips.build("hunt.mp4")
    assert region["frames"] == 4
    assert [(s["kind"], s["before"]["frame"], s["after"]["frame"]) for s in region["skips"]] == [
        ("lost", 10, 20), ("unknown", 30, 40)]   # 30 and 40 have no image
