"""The battle report's time between consecutive casts of a spell."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from tibiai.core import db
from tibiai.webui import report


@pytest.fixture
def intervals(tmp_path, monkeypatch):
    """Rows by spell, from (timestamp, game_time, player, words) casts and rune hits."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")
    monkeypatch.setattr(report, "output_dir", lambda stem: tmp_path)
    monkeypatch.setattr(report, "_load_spell_name_map", lambda: {
        "exori": "Berserk", "exura": "Light Healing", "adori mas flam": "Great Fireball"})

    def _frame(ts: str) -> int:
        return round(report._video_seconds(ts) * 60)

    def _build(casts: list[tuple], runes: list[tuple] = (), player: str = "Knight Name") -> dict:
        (tmp_path / "entity_map.json").write_text(json.dumps({"_you": "knight name"}))
        (tmp_path / "spell_log.json").write_text(json.dumps([
            {"timestamp": ts, "frame": _frame(ts), "game_time": gt, "player": who, "spell": words}
            for ts, gt, who, words in casts]))
        if runes:
            db.ingest_damage("hunt", pd.DataFrame([{
                "damage_id": i, "frame": _frame(ts), "timestamp": ts, "game_time": gt,
                "player": "you", "creature": "Rhindeer", "amount": 400, "source": rune,
            } for i, ts, gt, rune in runes]))
        out = report.build_cast_intervals("hunt", player)
        assert out["ready"]
        return {r["source"]: r for r in out["rows"]}
    return _build


def _gaps(row: dict) -> list[float]:
    return [p["v"] for p in row["points"]]


def test_gaps_run_between_casts_of_the_same_spell_by_the_same_player(intervals):
    rows = intervals([
        ("00:10.00", "10:00:10", "Knight Name", "exori"),
        ("00:11.00", "10:00:11", "Knight Name", "exura"),
        ("00:12.00", "10:00:12", "Someone Else", "exori"),
        ("00:14.50", "10:00:14", "Knight Name", "exori"),
        ("00:20.50", "10:00:20", "Knight Name", "exori")])
    assert set(rows) == {"Berserk"}
    assert _gaps(rows["Berserk"]) == [4.5, 6.0]
    assert rows["Berserk"]["mean"] == pytest.approx(5.25)


def test_gaps_over_a_minute_are_counted_but_not_averaged(intervals):
    row = intervals([
        ("00:10.00", "10:00:10", "Knight Name", "exori"),
        ("00:20.00", "10:00:20", "Knight Name", "exori"),
        ("01:20.00", "10:01:20", "Knight Name", "exori"),
        ("02:20.50", "10:02:20", "Knight Name", "exori")])["Berserk"]
    assert _gaps(row) == [10.0, 60.0]
    assert row["over"] == 1


def test_lines_read_off_one_frame_use_the_log_clock(intervals):
    # A full scroll: three casts on one frame, the first of them read before.
    row = intervals([
        ("00:10.00", "10:00:10", "Knight Name", "exori"),
        ("00:30.00", "10:00:10", "Knight Name", "exori"),
        ("00:30.00", "10:00:18", "Knight Name", "exori"),
        ("00:30.00", "10:00:29", "Knight Name", "exori")])["Berserk"]
    assert _gaps(row) == [8.0, 11.0]


def test_casts_a_second_apart_on_one_frame_are_not_simultaneous(intervals):
    row = intervals([
        ("00:10.00", "10:00:10", "Knight Name", "exori"),
        ("00:13.00", "10:00:12", "Knight Name", "exori"),
        ("00:13.00", "10:00:13", "Knight Name", "exori"),
        ("00:15.20", "10:00:15", "Knight Name", "exori")])["Berserk"]
    assert _gaps(row) == [2.0, 1.0, 2.2]


def test_a_hunt_past_midnight_keeps_its_order(intervals):
    row = intervals([
        ("00:10.00", "23:59:50", "Knight Name", "exori"),
        ("00:18.00", "23:59:58", "Knight Name", "exori"),
        ("00:26.00", "00:00:06", "Knight Name", "exori")])["Berserk"]
    assert _gaps(row) == [8.0, 8.0]


def test_runes_come_from_damage_and_making_them_does_not_count(intervals):
    rows = intervals(
        [("00:01.00", "10:00:01", "Knight Name", "adori mas flam"),
         ("00:03.00", "10:00:03", "Knight Name", "adori mas flam"),
         ("00:05.00", "10:00:05", "Knight Name", "hi"),
         ("00:06.00", "10:00:06", "Knight Name", "hi")],
        # Two creatures hit by the first rune: still one use of it.
        runes=[(1, "00:10.00", "10:00:10", "great fireball"),
               (1, "00:10.00", "10:00:10", "great fireball"),
               (2, "00:14.00", "10:00:14", "great fireball")])
    assert set(rows) == {"Great Fireball"}
    assert _gaps(rows["Great Fireball"]) == [4.0]
    assert rows["Great Fireball"]["words"] is None
