"""Video facts, stills and hunt headlines the recordings list is built from."""

from __future__ import annotations

import cv2
import numpy as np
import pandas as pd
import pytest

from tibiai import paths
from tibiai.core import db
from tibiai.webui import media, report, videos_meta


@pytest.fixture
def video(tmp_path, monkeypatch):
    """A 2 second, 320x240 recording that is dark, then white from the middle."""
    videos = tmp_path / "videos"
    videos.mkdir()
    monkeypatch.setattr(videos_meta, "VIDEOS_DIR", videos)
    monkeypatch.setattr(paths, "OUTPUT_ROOT", tmp_path / "output")
    path = videos / "hunt.mp4"
    out  = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 240))
    for i in range(20):
        out.write(np.full((240, 320, 3), 255 if i >= 8 else 0, np.uint8))
    out.release()
    return path


def test_probe_reads_length_and_resolution(video):
    info = media.probe("hunt.mp4")
    assert (info["duration_s"], info["width"], info["height"]) == (2, 320, 240)
    assert info["size_bytes"] == video.stat().st_size


def test_probe_notices_a_changed_file(video):
    media.probe("hunt.mp4")
    video.write_bytes(b"")
    assert media.probe("hunt.mp4") == {
        "size_bytes": 0, "duration_s": None, "width": None, "height": None}


def test_still_is_the_middle_frame_and_is_cached(video, monkeypatch):
    full = media.still("hunt.mp4", "full")
    frame = cv2.imdecode(np.frombuffer(full, np.uint8), cv2.IMREAD_COLOR)
    assert frame.shape == (240, 320, 3) and frame.mean() > 250

    monkeypatch.setattr(media.cv2, "VideoCapture", None)      # a second decode would fail
    assert media.still("hunt.mp4", "full") == full


def test_unknown_layout_still_gets_a_game_crop(video):
    game = media.still("hunt.mp4", "game")
    assert cv2.imdecode(np.frombuffer(game, np.uint8), cv2.IMREAD_COLOR).shape[:2] == (120, 128)


def test_unreadable_video_has_no_still(video):
    video.write_bytes(b"")
    with pytest.raises(RuntimeError):
        media.still("hunt.mp4", "full")


def test_summaries_total_the_hits_with_a_known_player(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")
    monkeypatch.setattr(report, "_player_display_map", lambda stem: {"you": "Hero"})
    hits = [("you", "Dragon", 100, True), ("you", "Rat", 10, False),
            ("Friend", "Dragon", 50, False), (None, "Dragon", 999, True)]
    db.ingest_damage("hunt", pd.DataFrame([{
        "damage_id": i, "frame": i, "timestamp": "0.00", "game_time": f"00:0{i}:00",
        "player": p, "creature": c, "amount": a, "kill": k, "critical": False,
    } for i, (p, c, a, k) in enumerate(hits)]), db_path=db.DB_PATH)

    s = report.build_summaries()["hunt"]
    assert (s["damage"], s["kills"]) == (160, 1)
    assert s["players"]   == [{"name": "Hero", "damage": 110, "kills": 1},
                              {"name": "Friend", "damage": 50, "kills": 0}]
    assert s["creatures"] == [{"name": "Dragon", "damage": 150, "kills": 1},
                              {"name": "Rat", "damage": 10, "kills": 0}]
