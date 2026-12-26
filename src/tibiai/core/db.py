"""
Global SQLite store for damage + loot stats.

One file (``output/tibiai.db``) holds every hunt's per-hit damage rows, per-drop
loot rows, creature self-heals and mana drains, keyed to a ``videos`` row by
stem. The
pipeline keeps
writing the per-video CSVs; ``damage_summary.py`` / ``loot_summary.py`` also
call the ingest helpers here so the same data lands in the DB. The webui report
endpoint queries the DB (with optional frame windows) instead of re-reading CSVs.

Ingest is idempotent: re-running a stage deletes that video's existing rows and
re-inserts, so counts never drift on re-runs.

Nothing in the schema is video-specific, so cross-hunt/lifetime queries are a
straight ``JOIN`` away (planned for later).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from tibiai.paths import DB_PATH

# Columns mirrored 1:1 from damage.csv / loot.csv (order defines insert order).
_DAMAGE_COLS = [
    "damage_id", "frame", "timestamp", "game_time", "player", "creature",
    "amount", "critical", "source", "kill", "bonus_raw", "is_bounty",
    "is_prey", "is_exposed", "charms", "recovery_hp", "recovery_mana",
    "true_damage", "amount_elem_corrected", "is_echo", "skip",
]
_LOOT_COLS = [
    "loot_id", "frame", "timestamp", "game_time", "creature", "item",
    "count", "raw_item",
]
# Creature self-heals ("A betrayed wraith healed itself for 537 hitpoints"),
# lifted straight out of battle_log.json by damage_summary.
_HEALING_COLS = ["frame", "timestamp", "game_time", "creature", "amount"]
# Mana a creature drained off a player ("You lose 67 mana due to an attack by
# a lost berserker"), same provenance as the heals.
_MANA_DRAIN_COLS = ["frame", "timestamp", "game_time", "player", "creature",
                    "amount"]
# Damage a creature did to a player. ``creature`` is null where the log names no
# attacker ("You lose 5 hitpoints"), which is mostly poison and burning.
_DAMAGE_TAKEN_COLS = ["frame", "timestamp", "game_time", "player", "creature",
                      "amount", "log_pos"]
_BOOL_COLS = {"critical", "kill", "is_bounty", "is_prey", "is_exposed", "is_echo",
              "skip"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id          INTEGER PRIMARY KEY,
    stem        TEXT UNIQUE NOT NULL,
    title       TEXT,
    dungeon     TEXT,
    party       TEXT,
    t_start     TEXT,
    t_end       TEXT,
    duration_s  INTEGER,
    ingested_at TEXT
);

CREATE TABLE IF NOT EXISTS damage (
    id                    INTEGER PRIMARY KEY,
    video_id              INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    damage_id             INTEGER,
    frame                 INTEGER,
    timestamp             TEXT,
    game_time             TEXT,
    player                TEXT,
    creature              TEXT,
    amount                INTEGER,
    critical              INTEGER,
    source                TEXT,
    kill                  INTEGER,
    bonus_raw             TEXT,
    is_bounty             INTEGER,
    is_prey               INTEGER,
    is_exposed            INTEGER,
    charms                TEXT,
    recovery_hp           INTEGER,
    recovery_mana         INTEGER,
    true_damage           REAL,
    amount_elem_corrected REAL,
    is_echo               INTEGER,
    skip                  INTEGER
);

CREATE TABLE IF NOT EXISTS loot (
    id        INTEGER PRIMARY KEY,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    loot_id   INTEGER,
    frame     INTEGER,
    timestamp TEXT,
    game_time TEXT,
    creature  TEXT,
    item      TEXT,
    count     INTEGER,
    raw_item  TEXT
);

CREATE TABLE IF NOT EXISTS healing (
    id        INTEGER PRIMARY KEY,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    frame     INTEGER,
    timestamp TEXT,
    game_time TEXT,
    creature  TEXT,
    amount    INTEGER
);

CREATE TABLE IF NOT EXISTS mana_drain (
    id        INTEGER PRIMARY KEY,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    frame     INTEGER,
    timestamp TEXT,
    game_time TEXT,
    player    TEXT,
    creature  TEXT,
    amount    INTEGER
);

CREATE TABLE IF NOT EXISTS damage_taken (
    id        INTEGER PRIMARY KEY,
    video_id  INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    frame     INTEGER,
    timestamp TEXT,
    game_time TEXT,
    player    TEXT,
    creature  TEXT,
    amount    INTEGER,
    log_pos   INTEGER
);

CREATE INDEX IF NOT EXISTS ix_damage_video_frame    ON damage(video_id, frame);
CREATE INDEX IF NOT EXISTS ix_damage_video_creature ON damage(video_id, creature);
CREATE INDEX IF NOT EXISTS ix_damage_video_source   ON damage(video_id, source);
CREATE INDEX IF NOT EXISTS ix_damage_video_player   ON damage(video_id, player);
CREATE INDEX IF NOT EXISTS ix_loot_video_creature   ON loot(video_id, creature);
CREATE INDEX IF NOT EXISTS ix_healing_video_creature ON healing(video_id, creature);
CREATE INDEX IF NOT EXISTS ix_mana_drain_video_creature ON mana_drain(video_id, creature);
CREATE INDEX IF NOT EXISTS ix_damage_taken_video_player ON damage_taken(video_id, player);
"""


# ---------------------------------------------------------------------------
# Connection / schema
# ---------------------------------------------------------------------------

# Columns added after the schema first shipped. CREATE TABLE IF NOT EXISTS is a
# no-op against an existing DB, so each one needs an explicit ALTER here. Keep
# them last in _SCHEMA too — ALTER TABLE can only append — so a fresh DB and a
# migrated one end up with identical column order.
_ADDED_COLUMNS = [
    ("damage", "is_echo", "INTEGER"),
    ("damage", "skip", "INTEGER"),
    ("damage_taken", "log_pos", "INTEGER"),
]


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open the DB (creating it + the schema if needed). Foreign keys on."""
    path = Path(db_path) if db_path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    for table, col, decl in _ADDED_COLUMNS:
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_seconds(t: str) -> int:
    parts = str(t).split(":")
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + int(float(s))
    m, s = parts
    return int(m) * 60 + int(float(s))


def _time_meta(df: pd.DataFrame) -> dict:
    """Derive t_start/t_end/duration_s from the game_time column."""
    if "game_time" not in df.columns:
        return {}
    times = df["game_time"].dropna()
    if times.empty:
        return {}
    t_start, t_end = str(times.iloc[0]), str(times.iloc[-1])
    try:
        delta = _to_seconds(t_end) - _to_seconds(t_start)
        if delta < 0:
            delta += 86400  # wrapped past midnight
    except (ValueError, IndexError):
        delta = None
    return {"t_start": t_start, "t_end": t_end, "duration_s": delta}


def _coerce_bools(df: pd.DataFrame) -> pd.DataFrame:
    """Store boolean-ish columns as 0/1 ints (CSV re-reads give strings)."""
    df = df.copy()
    for col in _BOOL_COLS & set(df.columns):
        df[col] = (
            df[col]
            .map(lambda v: 1 if str(v).strip().lower() in ("true", "1", "1.0") else 0)
            .astype("Int64")
        )
    return df


def upsert_video(conn: sqlite3.Connection, stem: str, meta: dict | None = None) -> int:
    """Insert-or-update the videos row for ``stem``; return its id.

    Only non-null meta fields overwrite existing values, so a later loot ingest
    won't wipe the time span recorded by the damage ingest (and vice versa).
    """
    meta = meta or {}
    conn.execute(
        "INSERT INTO videos(stem, ingested_at) VALUES(?, ?) "
        "ON CONFLICT(stem) DO NOTHING",
        (stem, datetime.now(UTC).isoformat(timespec="seconds")),
    )
    fields = {k: v for k, v in {
        "title": meta.get("title", stem),
        "dungeon": meta.get("dungeon"),
        "party": meta.get("party"),
        "t_start": meta.get("t_start"),
        "t_end": meta.get("t_end"),
        "duration_s": meta.get("duration_s"),
    }.items() if v is not None}
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE videos SET {sets}, "
            f"ingested_at = ? WHERE stem = ?",
            (*fields.values(),
             datetime.now(UTC).isoformat(timespec="seconds"), stem),
        )
    row = conn.execute("SELECT id FROM videos WHERE stem = ?", (stem,)).fetchone()
    return int(row["id"])


def _ingest(table: str, cols: list[str], stem: str, df: pd.DataFrame,
            meta: dict | None, db_path: Path | str | None) -> int:
    """Idempotently replace ``table`` rows for ``stem`` with ``df``."""
    conn = connect(db_path)
    try:
        vid = upsert_video(conn, stem, meta)
        conn.execute(f"DELETE FROM {table} WHERE video_id = ?", (vid,))
        payload = _coerce_bools(df)
        keep = [c for c in cols if c in payload.columns]
        payload = payload[keep].copy()
        payload.insert(0, "video_id", vid)
        payload.to_sql(table, conn, if_exists="append", index=False)
        conn.commit()
        return len(payload)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Public ingest API (called from damage_summary.py / loot_summary.py)
# ---------------------------------------------------------------------------

def ingest_damage(stem: str, df: pd.DataFrame, meta: dict | None = None,
                  db_path: Path | str | None = None) -> int:
    """Replace this video's damage rows. Derives time span from ``df``."""
    full_meta = {**_time_meta(df), **(meta or {})}
    return _ingest("damage", _DAMAGE_COLS, stem, df, full_meta, db_path)


def ingest_loot(stem: str, df: pd.DataFrame, meta: dict | None = None,
                db_path: Path | str | None = None) -> int:
    """Replace this video's loot rows."""
    return _ingest("loot", _LOOT_COLS, stem, df, meta or {}, db_path)


def ingest_healing(stem: str, df: pd.DataFrame, meta: dict | None = None,
                   db_path: Path | str | None = None) -> int:
    """Replace this video's creature self-heal rows."""
    return _ingest("healing", _HEALING_COLS, stem, df, meta or {}, db_path)


def ingest_mana_drain(stem: str, df: pd.DataFrame, meta: dict | None = None,
                      db_path: Path | str | None = None) -> int:
    """Replace this video's mana-drain rows."""
    return _ingest("mana_drain", _MANA_DRAIN_COLS, stem, df, meta or {}, db_path)


def ingest_damage_taken(stem: str, df: pd.DataFrame, meta: dict | None = None,
                        db_path: Path | str | None = None) -> int:
    """Replace this video's damage-taken rows."""
    return _ingest("damage_taken", _DAMAGE_TAKEN_COLS, stem, df, meta or {}, db_path)


# ---------------------------------------------------------------------------
# Read helpers (used by the report backend)
# ---------------------------------------------------------------------------

def video_id_for(conn: sqlite3.Connection, stem: str) -> int | None:
    row = conn.execute("SELECT id FROM videos WHERE stem = ?", (stem,)).fetchone()
    return int(row["id"]) if row else None


def load_damage(conn: sqlite3.Connection, video_id: int,
                start: int | None = None, end: int | None = None) -> pd.DataFrame:
    """Damage rows for a video, optionally windowed by frame [start, end]."""
    sql = "SELECT * FROM damage WHERE video_id = ?"
    params: list = [video_id]
    if start is not None:
        sql += " AND frame >= ?"
        params.append(start)
    if end is not None:
        sql += " AND frame <= ?"
        params.append(end)
    sql += " ORDER BY frame"
    return pd.read_sql_query(sql, conn, params=params)


def load_healing(conn: sqlite3.Connection, video_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM healing WHERE video_id = ? ORDER BY frame",
        conn, params=[video_id],
    )


def load_mana_drain(conn: sqlite3.Connection, video_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM mana_drain WHERE video_id = ? ORDER BY frame",
        conn, params=[video_id],
    )


def load_damage_taken(conn: sqlite3.Connection, video_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM damage_taken WHERE video_id = ? ORDER BY frame, id",
        conn, params=[video_id],
    )


def load_loot(conn: sqlite3.Connection, video_id: int) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT * FROM loot WHERE video_id = ? ORDER BY frame",
        conn, params=[video_id],
    )
