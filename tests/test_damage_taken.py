"""Damage players take: which log lines count, and per hit or per moment."""

from __future__ import annotations

import pytest

from tibiai.core import db
from tibiai.pipeline.damage_summary import build_damage_taken_table
from tibiai.webui import report


def line(kind, amount, creature=None, frame=100, game_time="00:01:00", **extra):
    return {"type": kind, "frame": frame, "timestamp": "0.00", "game_time": game_time,
            "amount": amount, **({"creature": creature} if creature else {}), **extra}


@pytest.fixture
def taken(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")
    monkeypatch.setattr(report, "output_dir", lambda stem: tmp_path)

    def _build(entries, player="you"):
        db.ingest_damage_taken("hunt", build_damage_taken_table(entries))
        return {r["creature"]: r for r in report.build_damage_taken("hunt", player)["rows"]}
    return _build


def test_only_hits_on_players_are_kept():
    df = build_damage_taken_table([
        line("damage_taken", 500, "Harpy"),
        line("damage_taken_by_player", 300, "Harpy", player="The Trooper"),
        line("damage_taken_by_player", 200, "Harpy", player="A gorger inferniarch"),
        line("entity_damage_no_source", 14, entity="The Trooper"),
        line("damage_taken", 90, "Thundergiant"),
        line("damage_dealt", 999, "Harpy"),
    ], exclude=["Thundergiant"])
    assert df[["player", "amount"]].values.tolist() == [
        ["you", 500], ["The Trooper", 300], ["The Trooper", 14]]


def test_hits_on_one_frame_group_per_creature(taken):
    rows = taken([
        line("damage_taken", 549, "Harpy"), line("damage_taken", 430, "Harpy"),
        line("damage_taken", 100, "Boar Man"), line("damage_taken", 21, "Harpy", frame=160),
    ])
    assert rows["Harpy"]["total"] == 1000
    assert rows["Harpy"]["split"]   == {"hits": 3, "avg": pytest.approx(1000 / 3), "max": 549}
    assert rows["Harpy"]["grouped"] == {"hits": 2, "avg": 500, "max": 979}
    assert rows["Boar Man"]["grouped"]["hits"] == 1


def test_a_page_of_log_read_off_one_frame_is_not_one_moment(taken):
    rows = taken([line("damage_taken", 10, "Harpy", game_time="00:01:00"),
                  line("damage_taken", 20, "Harpy", game_time="00:01:04")])
    assert rows["Harpy"]["grouped"]["hits"] == 2


def test_damage_without_an_attacker_comes_last(taken):
    rows = taken([line("damage_taken_no_source", 900), line("damage_taken", 10, "Harpy")])
    assert list(rows) == ["Harpy", None]


def test_players_are_kept_apart(taken):
    entries = [line("damage_taken", 10, "Harpy"),
               line("damage_taken_by_player", 70, "Harpy", player="The Trooper")]
    assert taken(entries, player="The Trooper")["Harpy"]["total"] == 70
