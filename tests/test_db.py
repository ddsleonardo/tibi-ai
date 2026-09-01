"""The cross-hunt stats DB, against a throwaway SQLite file."""

from __future__ import annotations

import pandas as pd
import pytest

from tibiai.core import db


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "tibiai.db"


def damage_rows(n: int = 3) -> pd.DataFrame:
    return pd.DataFrame([{
        "damage_id": i, "frame": 100 + i, "timestamp": f"{i}.00",
        "game_time": "00:01:00", "player": "you", "creature": "Iks Yapunac",
        "amount": 400 + i, "critical": False, "source": "thunderstorm",
        "kill": False, "bonus_raw": None, "is_bounty": False, "is_prey": False,
        "is_exposed": False, "charms": None, "recovery_hp": 0,
        "recovery_mana": 10, "is_echo": False,
    } for i in range(n)])


def test_ingest_then_read_back(db_path):
    assert db.ingest_damage("hunt", damage_rows(3), db_path=db_path) == 3
    conn = db.connect(db_path)
    try:
        vid = db.video_id_for(conn, "hunt")
        assert vid is not None
        assert len(db.load_damage(conn, vid)) == 3
    finally:
        conn.close()


def test_reingest_replaces_rather_than_duplicates(db_path):
    """Re-running a stage must not double a hunt's rows."""
    db.ingest_damage("hunt", damage_rows(3), db_path=db_path)
    db.ingest_damage("hunt", damage_rows(3), db_path=db_path)
    conn = db.connect(db_path)
    try:
        assert len(db.load_damage(conn, db.video_id_for(conn, "hunt"))) == 3
    finally:
        conn.close()


def test_reingest_shrinks_when_the_new_run_has_fewer_rows(db_path):
    db.ingest_damage("hunt", damage_rows(5), db_path=db_path)
    db.ingest_damage("hunt", damage_rows(2), db_path=db_path)
    conn = db.connect(db_path)
    try:
        assert len(db.load_damage(conn, db.video_id_for(conn, "hunt"))) == 2
    finally:
        conn.close()


def test_hunts_stay_separate(db_path):
    db.ingest_damage("hunt_a", damage_rows(3), db_path=db_path)
    db.ingest_damage("hunt_b", damage_rows(2), db_path=db_path)
    conn = db.connect(db_path)
    try:
        assert len(db.load_damage(conn, db.video_id_for(conn, "hunt_a"))) == 3
        assert len(db.load_damage(conn, db.video_id_for(conn, "hunt_b"))) == 2
    finally:
        conn.close()


def test_load_damage_honours_a_frame_window(db_path):
    db.ingest_damage("hunt", damage_rows(5), db_path=db_path)
    conn = db.connect(db_path)
    try:
        vid = db.video_id_for(conn, "hunt")
        assert len(db.load_damage(conn, vid, start=101, end=102)) == 2
    finally:
        conn.close()


def test_unknown_video_has_no_id(db_path):
    db.ingest_damage("hunt", damage_rows(1), db_path=db_path)
    conn = db.connect(db_path)
    try:
        assert db.video_id_for(conn, "never_processed") is None
    finally:
        conn.close()


def test_ingesting_an_empty_table_is_not_an_error(db_path):
    assert db.ingest_damage("hunt", damage_rows(0), db_path=db_path) == 0
