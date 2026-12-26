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
        for i, e in enumerate(entries):
            e["line"] = i
        db.ingest_damage_taken("hunt", build_damage_taken_table(entries, server_log=entries))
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


def test_consecutive_hits_group_per_creature(taken):
    rows = taken([
        line("damage_taken", 549, "Harpy"), line("damage_taken", 430, "Harpy"),
        line("damage_taken", 100, "Boar Man"), line("damage_taken", 21, "Harpy", frame=160),
    ])
    assert rows["Harpy"]["total"] == 1000
    assert rows["Harpy"]["split"]   == {"hits": 3, "avg": pytest.approx(1000 / 3), "max": 549}
    assert rows["Harpy"]["grouped"] == {"hits": 2, "avg": 500, "max": 979}
    assert rows["Boar Man"]["grouped"]["hits"] == 1


@pytest.mark.parametrize("between", [
    line("damage_taken", 100, "Boar Man"),
    line("damage_taken_by_player", 100, "Harpy", player="The Trooper"),
    line("self_heal", 280),
    line("loot", 0, "Harpy"),
])
def test_anything_in_between_splits_a_group(taken, between):
    rows = taken([line("damage_taken", 10, "Harpy"), dict(between), line("damage_taken", 20, "Harpy")])
    assert rows["Harpy"]["grouped"] == {"hits": 2, "avg": 15, "max": 20}


def test_messages_the_parser_set_aside_split_a_group_and_wrapped_ones_do_not():
    hits = [line("damage_taken", a, "Harpy", line=n) for a, n in ((10, 1), (20, 3), (30, 5))]
    # The first hit wraps over lines 1 and 2; line 4 is loot, which has its own log.
    log = [{"frame": 100, "line": n} for n in (1, 3, 4, 5)]
    df = build_damage_taken_table(hits, server_log=log)
    assert report._moments(df).tolist() == [1, 1, 2]
    # Without the server log there is no telling, so nothing is joined.
    assert report._moments(build_damage_taken_table(hits)).nunique() == 3


def test_hits_read_off_the_chat_pane_are_not_joined_up():
    log = [{"frame": 100, "line": n} for n in (1, 2)]
    hits = [line("damage_taken", 10, "Harpy", line=1, log_source="server_log"),
            line("damage_taken", 20, "Harpy", line=2, log_source="local_chat")]
    assert build_damage_taken_table(hits, server_log=log)["log_pos"].notna().tolist() == [True, False]


def test_a_page_of_log_read_off_one_frame_is_not_one_moment(taken):
    rows = taken([line("damage_taken", 10, "Harpy", game_time="00:01:00"),
                  line("damage_taken", 20, "Harpy", game_time="00:01:04")])
    assert rows["Harpy"]["grouped"]["hits"] == 2


def test_damage_without_an_attacker_comes_last(taken):
    rows = taken([line("damage_taken_no_source", 900), line("damage_taken", 10, "Harpy")])
    assert list(rows) == ["Harpy", None]


def test_the_browser_lists_every_hit_in_frame_order(taken, monkeypatch):
    monkeypatch.setattr(report, "_player_display_map", lambda stem: {"you": "Ashiok"})
    taken([line("damage_taken_no_source", 5, frame=160), line("damage_taken", 549, "Harpy"),
           line("damage_taken_by_player", 430, "Harpy", player="The Trooper")])
    rows = report.build_taken_instances("hunt")["rows"]
    assert [(r["frame"], r["creature"], r["player"], r["amount"]) for r in rows] == [
        (100, "Harpy", "Ashiok", 549), (100, "Harpy", "The Trooper", 430), (160, None, "Ashiok", 5)]
    assert not report.build_taken_instances("other")["ready"]


def test_players_are_kept_apart(taken):
    entries = [line("damage_taken", 10, "Harpy"),
               line("damage_taken_by_player", 70, "Harpy", player="The Trooper")]
    assert taken(entries, player="The Trooper")["Harpy"]["total"] == 70
