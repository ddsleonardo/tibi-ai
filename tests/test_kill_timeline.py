"""The battle report's timeline of kills, and the lulls it points out."""

from __future__ import annotations

import pandas as pd
import pytest

from tibiai.core import db
from tibiai.webui import report


@pytest.fixture
def timeline(tmp_path, monkeypatch):
    """Ingest (timestamp, player, kill) hits at 60 fps and build their timeline."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")

    def _build(hits: list[tuple], duration_s: float | None = None) -> dict:
        db.ingest_damage("hunt", pd.DataFrame([{
            "damage_id": i, "frame": round(report._video_seconds(ts) * 60), "timestamp": ts,
            "game_time": "00:01:00", "player": player, "creature": "Rhindeer",
            "amount": 400, "kill": kill,
        } for i, (ts, player, kill) in enumerate(hits)]))
        return report.build_kill_timeline("hunt", duration_s)
    return _build


def test_only_kills_by_known_players_count(timeline):
    out = timeline([("00:10.00", "you", True), ("00:12.00", "you", False),
                    ("00:14.00", None, True), ("01:20.50", "you", True)])
    assert [k["t"] for k in out["kills"]] == [10.0, 80.5]
    assert out["fps"] == pytest.approx(60)


def test_long_stretches_without_a_kill_are_idle_at_either_end_too(timeline):
    out = timeline([("00:40.00", "you", True), ("00:69.00", "you", True),
                    ("01:39.00", "you", True)], duration_s=200)
    assert out["idle"] == [{"start": 0.0, "end": 40.0}, {"start": 69.0, "end": 99.0},
                           {"start": 99.0, "end": 200}]


def test_a_hunt_without_kills_has_no_timeline(timeline):
    assert timeline([("00:10.00", "you", False)], duration_s=60)["kills"] == []
