"""
Battle-report data builder for the webui.

Queries the global stats DB (lib/db.py) for one video's damage rows and returns
JSON-serialisable dicts for the Svelte frontend.

Scope note: the aggregation layer (tiles, timeline, attribution, crit/charm
rates, distributions, loot) was stripped out — the analysis is being rebuilt
from scratch. What exists so far: `build_instances` for the damage-instance
table, `build_report` for the hunt's header meta, and — for the rebuilt
per-player analysis — `build_spell_usage` and `build_charm_usage`.
The old aggregation code lives in git history (see commit 7f47582's parent).
"""

from __future__ import annotations

import json

import pandas as pd

from .videos_meta import REPO_ROOT

import sys as _sys
if str(REPO_ROOT) not in _sys.path:
    _sys.path.insert(0, str(REPO_ROOT))

from lib import db  # noqa: E402

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower",
    "thunderstorm", "sudden death",
}

# Not a spell — a passive counter-hit, tagged as its own source by
# damage_summary so it can be told apart from what we actually cast.
REFLECT_SOURCE = "damage reflection"

# A player earns their own analysis tab once they land at least this many damage
# instances per minute of footage. Anything below is OCR noise or a passer-by who
# got one hit in — not a participant worth a tab.
MIN_INSTANCES_PER_MINUTE = 1.0

# Charms come in two flavours and the log tags them the same way, so the split
# has to be hard-coded. A crit charm modifies the hit it is tagged on: the row is
# ordinary damage that happened to be amplified. Every other charm the log tags
# is a "proc" charm — the row *is* the extra damage instance the charm generated,
# on top of (and just before) the real hit.
CRIT_CHARMS = {"low blow charm", "savage blow charm"}

# Trigger chance per charm tier (%), from the TibiaWiki charm list
# (https://tibiawiki.dev/api/charms?expand=true), shown as a reference on the
# rate chart. Savage Blow is absent on purpose: it has no roll of its own, it
# amplifies crit damage, so the log tags *every* crit on its creature and the
# rate we measure there is the character's crit rate, not a charm proc rate.
CHARM_TIERS = {
    "low blow charm":     [4.0, 8.0, 9.0],
    "carnage charm":      [10.0, 20.0, 22.0],
    **{f"{c} charm": [5.0, 10.0, 11.0] for c in (
        "zap", "freeze", "enflame", "poison", "curse", "wound",
        "divine wrath", "overpower", "overflux",
    )},
}


# ---------------------------------------------------------------------------
# Reference-data maps (spell names, player display)
# ---------------------------------------------------------------------------

def _load_spell_name_map() -> dict[str, str]:
    path = REPO_ROOT / "spells.json"
    if not path.exists():
        return {}
    with open(path) as f:
        spells = json.load(f)
    return {s["words"]: s["name"] for s in spells if s.get("words") and s.get("name")}


def _apply_spell_names(df: pd.DataFrame, name_map: dict[str, str]) -> pd.DataFrame:
    if not name_map:
        return df
    df = df.copy()

    def _map(s):
        if not isinstance(s, str):
            return s
        if s in name_map:
            return name_map[s]
        if s.lower() in DAMAGE_RUNES or s.lower() == REFLECT_SOURCE:
            return s.title()
        return s

    df["source"] = df["source"].apply(_map)
    return df


def _player_display_map(stem: str) -> dict[str, str]:
    path = db.REPO_ROOT / "output" / stem / "entity_map.json"
    if not path.exists():
        return {}
    with open(path) as f:
        em = json.load(f)
    you = em.get("_you")
    return {"you": str(you).title()} if you else {}


def _is_unknown(name) -> bool:
    if not isinstance(name, str):
        return True
    n = name.strip()
    return n == "" or n == "(unknown)"


def _as_bool(series: pd.Series) -> pd.Series:
    """DB stores bools as 0/1 ints; CSV re-reads may give strings — normalise."""
    return series.map(lambda v: str(v).strip().lower() in ("true", "1", "1.0"))


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def build_instances(stem: str, start: int | None = None,
                    end: int | None = None) -> dict:
    """Flat list of damage instances for the frame viewer, optionally windowed.

    Each row carries the video frame index (seekable via the /frame endpoint),
    plus the display-friendly fields the table shows. Sources are spell-name
    mapped and players run through the display map, same as build_report.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB",
                    "rows": []}
        df = db.load_damage(conn, vid, start, end)
    finally:
        conn.close()

    if df.empty:
        return {"ready": True, "rows": [], "count": 0}

    df = _apply_spell_names(df, _load_spell_name_map())
    disp = _player_display_map(stem)

    # Vectorised assembly — iterrows()/per-row Series here cost ~350ms on a
    # 6k-row hunt; zipping plain Python lists is an order of magnitude faster.
    def _col_str(name):
        return [None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)
                for v in df[name].where(df[name].notna(), None).tolist()]

    def _col_int(name):
        return [None if pd.isna(v) else int(v) for v in df[name].tolist()]

    def _bool_col(name):
        return _as_bool(df[name]).tolist() if name in df.columns else [False] * len(df)

    frames    = [int(v) for v in df["frame"].tolist()]
    game_time = _col_str("game_time")
    players   = [disp.get(p, p) for p in df["player"].tolist()]
    creatures = _col_str("creature")
    sources   = ["" if _is_unknown(s) else str(s) for s in df["source"].tolist()]
    amounts   = [int(v) for v in df["amount"].tolist()]
    dmg_ids   = _col_int("damage_id")
    kills     = _bool_col("kill")
    crit, bounty, prey, exposed = (
        _bool_col("critical"), _bool_col("is_bounty"),
        _bool_col("is_prey"), _bool_col("is_exposed"),
    )

    rows = []
    for i in range(len(df)):
        mparts = []
        if crit[i]:    mparts.append("crit")
        if bounty[i]:  mparts.append("bounty")
        if prey[i]:    mparts.append("prey")
        if exposed[i]: mparts.append("exposed")
        rows.append({
            "frame": frames[i], "game_time": game_time[i], "player": players[i],
            "creature": creatures[i], "source": sources[i], "amount": amounts[i],
            "damage_id": dmg_ids[i], "kill": kills[i],
            "mods": ", ".join(mparts) or "—",
        })
    return {"ready": True, "rows": rows, "count": len(rows)}


def _events(df: pd.DataFrame) -> pd.DataFrame:
    """Collapse per-hit rows into one row per damage event.

    An event is a ``(player, damage_id, source)`` triple: damage_id groups hits
    by frame, so one cast that struck five creatures is five rows sharing an id.
    The player is in the key because frames are shared — two players hitting on
    the same frame are two events. The source is in the key because a frame can
    hold more than one source: damage reflection fires off the creature's turn
    and lands on the same frame as our own spell. Unattributed hits key on NaN
    and become the unknown bucket.

    Returns columns: source, words (the raw incantation), hits, damage.
    """
    df = df.copy()
    df["source"] = df["source"].where(~df["source"].map(_is_unknown))
    return df.groupby(["player", "damage_id", "source"], dropna=False).agg(
        hits=("amount", "size"), damage=("amount", "sum"),
        words=("source_raw", "first"),
    ).reset_index()


def build_spell_usage(stem: str, player: str | None = None) -> dict:
    """Damage events grouped by their source, for the spell-usage bar chart.

    ``player`` filters to one player (display name, as returned by build_report).

    Two buckets stay out of ``rows`` and are reported on their own instead, so
    the chart can note them without plotting a bar: ``unknown`` (unattributed
    events) and ``reflection`` — a passive proc that fires on nearly every
    creature turn, so as a bar it is ~18x the busiest real spell and flattens
    every other bar into a sliver.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        df = db.load_damage(conn, vid)
    finally:
        conn.close()

    zero = {"casts": 0, "hits": 0, "damage": 0}
    empty = {"ready": True, "player": player, "rows": [],
             "unknown": dict(zero), "reflection": dict(zero), "totals": dict(zero)}
    if df.empty:
        return empty

    disp = _player_display_map(stem)
    df = df.copy()
    df["player"] = [disp.get(p, p) for p in df["player"].tolist()]
    if player:
        df = df[df["player"] == player]
        if df.empty:
            return empty
    df["source_raw"] = df["source"]
    df = _apply_spell_names(df, _load_spell_name_map())

    ev = _events(df)
    is_reflect = ev["source"].str.lower() == REFLECT_SOURCE
    attributed = ev[ev["source"].notna() & ~is_reflect]
    by_source = attributed.groupby("source").agg(
        casts=("hits", "size"), hits=("hits", "sum"),
        damage=("damage", "sum"), words=("words", "first"),
    ).reset_index()
    by_source = by_source.sort_values("casts", ascending=False)

    rows = [{
        "source": str(r.source),
        "words": None if pd.isna(r.words) else str(r.words),
        "casts": int(r.casts), "hits": int(r.hits), "damage": int(r.damage),
    } for r in by_source.itertuples()]

    def _bucket(sub: pd.DataFrame) -> dict:
        return {"casts": int(len(sub)), "hits": int(sub["hits"].sum()),
                "damage": int(sub["damage"].sum())}

    return {
        "ready": True,
        "player": player,
        "rows": rows,
        "unknown": _bucket(ev[ev["source"].isna()]),
        "reflection": _bucket(ev[is_reflect]),
        "totals": {
            "casts": int(len(ev)),
            "hits": int(ev["hits"].sum()),
            "damage": int(ev["damage"].sum()),
        },
    }


def _split_charms(v) -> list[str]:
    """The DB stores the charm tags of one hit comma-joined; normalise to a list."""
    if not isinstance(v, str):
        return []
    return [c.strip().lower() for c in v.split(",") if c.strip()]


def _charm_label(charm: str) -> str:
    return charm[: -len(" charm")].title() if charm.endswith(" charm") else charm.title()


def build_charm_usage(stem: str, player: str | None = None) -> dict:
    """Charm triggers and trigger rate for one player, one row per charm.

    Counting a trigger depends on the flavour (see ``CRIT_CHARMS``):

    * **proc charms** roll once per creature hit, so every tagged row is one
      trigger — a spell that struck three of the charmed creature can produce
      anywhere from zero to three.
    * **crit charms** roll once per attack and then apply to every creature of
      that type the attack landed on, so the tagged rows of one ``damage_id``
      are a *single* trigger. These count over damage_ids.

    The rate is triggers over the rolls that could have produced them — the
    player's own *attacks* on the charmed creature:

    * proc charms: attack hits landed on the charmed creature, **plus** proc rows
      that killed it. A charm lands before the hit that spawned it, so a proc
      kill swallows the real hit's log line — without adding those back the
      denominator is short by exactly the luckiest rolls.
    * crit charms: damage_ids in which the player landed an attack on the
      charmed creature.

    Damage reflection is not an attack and never rolls a charm — across every
    hunt in the DB, not one reflection row crits or carries a charm tag. It is
    also roughly half of a knight's damage rows, so leaving it in the
    denominator halves their rates and makes tier-2 charms read as tier 1.

    Known bias, which stretches the denominators and so reads low: hits at or
    under ``damage_summary.MIN_DAMAGE`` never reach the DB, and a *teammate's*
    proc kill swallows our real hit the same way our own does but is invisible
    from this player's rows.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        df = db.load_damage(conn, vid)
    finally:
        conn.close()

    empty = {"ready": True, "player": player, "rows": [],
             "totals": {"triggers": 0, "damage": 0}}
    if df.empty or "charms" not in df.columns:
        return empty

    disp = _player_display_map(stem)
    df = df.copy()
    df["player"] = [disp.get(p, p) for p in df["player"].tolist()]
    if player:
        df = df[df["player"] == player]
    if df.empty:
        return empty

    tags = df["charms"].map(_split_charms)
    # A row is proc damage if any charm on it is a proc charm; crit-charm rows
    # stay "real" hits, because that is exactly what they are.
    is_proc = tags.map(lambda cs: any(c not in CRIT_CHARMS for c in cs))
    is_reflect = df["source"].fillna("").str.lower() == REFLECT_SOURCE
    kills = _as_bool(df["kill"]) if "kill" in df.columns else pd.Series(False, index=df.index)

    # Rolls come from attacks only: proc rows are the charm's own output, and
    # reflection is a passive counter-hit that rolls nothing.
    attacks = df[~is_proc & ~is_reflect]
    proc_kills = df[is_proc & kills]

    rows = []
    for charm in sorted({c for cs in tags for c in cs}):
        tagged = df[tags.map(lambda cs, c=charm: c in cs)]
        creatures = sorted(tagged["creature"].dropna().unique().tolist())
        on_creature = attacks["creature"].isin(creatures)
        crit_kind = charm in CRIT_CHARMS

        if crit_kind:
            triggers = int(tagged["damage_id"].nunique())
            opportunities = int(attacks[on_creature]["damage_id"].nunique())
        else:
            triggers = int(len(tagged))
            opportunities = int(on_creature.sum()) + int(
                proc_kills["creature"].isin(creatures).sum()
            )

        rows.append({
            "charm": charm,
            "label": _charm_label(charm),
            "kind": "crit" if crit_kind else "proc",
            "creature": creatures[0] if len(creatures) == 1 else ", ".join(creatures),
            "triggers": triggers,
            "hits": int(len(tagged)),
            "opportunities": opportunities,
            "rate": (triggers / opportunities) if opportunities else None,
            "damage": int(tagged["amount"].sum()),
            "expected": CHARM_TIERS.get(charm),
        })

    rows.sort(key=lambda r: r["triggers"], reverse=True)
    return {
        "ready": True,
        "player": player,
        "rows": rows,
        "totals": {
            "triggers": sum(r["triggers"] for r in rows),
            "damage": sum(r["damage"] for r in rows if r["kind"] == "proc"),
        },
    }


def _build_players(df: pd.DataFrame, disp: dict[str, str],
                   duration_s: int | None) -> list[dict]:
    """Per-player roster with the relevance verdict, busiest first.

    ``relevant`` drives whether the frontend gives the player their own tab. With
    no usable duration we can't compute a rate, so everyone who dealt damage
    counts as relevant rather than silently dropping the whole roster.
    """
    if "player" not in df.columns:
        return []
    known = df[df["player"].notna()]
    if known.empty:
        return []

    minutes = (duration_s / 60.0) if duration_s and duration_s > 0 else None
    kills = _as_bool(known["kill"]) if "kill" in known.columns else None

    players = []
    for name, grp in known.groupby("player", sort=False):
        instances = int(len(grp))
        per_min = (instances / minutes) if minutes else None
        players.append({
            "name": disp.get(name, name),
            "instances": instances,
            "damage": int(grp["amount"].sum()),
            "kills": int(kills.loc[grp.index].sum()) if kills is not None else 0,
            "per_min": round(per_min, 2) if per_min is not None else None,
            "relevant": per_min is None or per_min >= MIN_INSTANCES_PER_MINUTE,
        })
    players.sort(key=lambda p: p["instances"], reverse=True)
    return players


def build_report(stem: str) -> dict:
    """Header meta for one video: time span, frame range, player count."""
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        df = db.load_damage(conn, vid)
    finally:
        conn.close()

    if df.empty:
        return {"ready": False, "reason": "no damage rows for this video"}

    meta = db._time_meta(df)
    duration_s = meta.get("duration_s")
    players = _build_players(df, _player_display_map(stem), duration_s)
    return {
        "ready": True,
        "meta": {
            "stem": stem,
            "title": f"Hunt Analysis — {stem}",
            "t_start": meta.get("t_start", "?"),
            "t_end": meta.get("t_end", "?"),
            "duration_s": duration_s,
            "fmin": int(df["frame"].min()),
            "fmax": int(df["frame"].max()),
            "n_players": int(df["player"].dropna().nunique()),
            "players": players,
            "min_instances_per_minute": MIN_INSTANCES_PER_MINUTE,
        },
    }
