"""The harvester's decoder and scan loop, on a small synthetic recording."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from tibiai.core import video
from tibiai.core.video import read_frames
from tibiai.pipeline import frame_harvesting as harvest

FPS, W, H = 30, 320, 240
REGION    = {"x": 20, "y": 100, "w": 203, "h": 70, "line_start_phase": 1}
BOTTOM_Y  = 100 + 53             # the region's last text line
CHANGES   = [0, 25, 70, 71, 110]


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    """Four seconds in which the bottom chat line is replaced at CHANGES[1:]."""
    path = tmp_path_factory.mktemp("video") / "hunt.mp4"
    out  = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for i in range(120):
        frame = np.full((H, W, 3), 40, np.uint8)
        frame[:60] = (i * 2, 90, 200)                       # movement outside the region
        seen  = sum(c <= i for c in CHANGES)
        for block in range(8):
            x = 24 + block * 24 + (seen % 3) * 8
            frame[BOTTOM_Y : BOTTOM_Y + 11, x : x + 8] = (0, 230, 230)
        out.write(frame)
    out.release()
    return str(path)


def _harvest(recording, out, **kw):
    bg = np.full((REGION["h"], REGION["w"], 3), 40, np.uint8)
    manifest = harvest.harvest_video(recording, out, {"server_log": REGION},
                                     {"server_log": bg}, **kw)["server_log"]
    return {e["frame_number"]: open(e["crop_path"], "rb").read() for e in manifest}


def test_every_change_is_saved_on_its_own_frame(recording, tmp_path):
    assert list(_harvest(recording, tmp_path)) == CHANGES


def test_workers_find_exactly_what_one_scan_finds(recording, tmp_path, monkeypatch):
    monkeypatch.setattr(harvest, "WARMUP_FRAMES", 10)
    assert _harvest(recording, tmp_path / "a") == _harvest(recording, tmp_path / "b", workers=2)


def test_an_end_past_the_video_is_the_end_of_the_video(recording, tmp_path):
    found = _harvest(recording, tmp_path, start=2.0, end=999.0)
    assert list(found) == [60, 70, 71, 110]                 # 60: the first frame scanned


@pytest.mark.parametrize("start", [0, 1, 50])
def test_frames_and_numbers_match_opencv(recording, start):
    cap = cv2.VideoCapture(recording)
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    frames = read_frames(recording, start)
    for expected in range(start, start + 5):
        frame = next(frames)
        assert frame.number == expected
        assert np.array_equal(frame.bgr(), cap.read()[1])


def test_background_is_removed_by_the_largest_channel_difference():
    bg    = np.full((2, 3, 3), 50, np.uint8)
    frame = np.array([[[50, 50, 50], [80, 20, 50], [50, 81, 50]],
                      [[19, 50, 50], [255, 255, 255], [60, 60, 60]]], np.uint8)
    kept  = harvest.remove_background(frame, bg).any(axis=2)
    assert kept.tolist() == [[False, False, True], [True, True, False]]


def test_pixels_beyond_the_template_are_kept():
    frame = np.full((4, 4, 3), 50, np.uint8)
    kept  = harvest.remove_background(frame, frame[:2, :3]).any(axis=2)
    assert kept.sum() == 16 - 6 and not kept[:2, :3].any()


def test_a_crashing_decoder_check_means_no_graphics_card(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.touch()
    assert video.gpu_can_decode(str(broken)) is False
