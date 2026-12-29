"""
Battle-report data builder for the webui.

Queries the global stats DB (tibiai.core.db) for one video's damage rows and returns
JSON-serialisable dicts for the Svelte frontend.

Scope note: the aggregation layer (tiles, timeline, attribution, crit/charm
rates, distributions, loot) was stripped out — the analysis is being rebuilt
from scratch. What exists so far: `build_instances` for the damage-instance
table, `build_report` for the hunt's header meta, `build_creature_healing` for
the hunt-wide summary, and — for the rebuilt per-player analysis —
`build_spell_usage`, `build_cast_intervals`, `build_charm_usage`,
`build_crit_rates` and `build_damage_spread`. `build_loot_summary` covers per-creature drops.
The old aggregation code lives in git history (see commit 7f47582's parent).
"""

from __future__ import annotations

import itertools
import json

import pandas as pd

from tibiai.core import db
from tibiai.paths import ITEM_VALUES, ITEMS_JSON, SPELLS_JSON, output_dir

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower",
    "thunderstorm", "sudden death",
}

# Stackable currency: the only loot whose drop size varies enough for a
# min/max to say anything. Everything else drops in ones.
COIN_ITEMS = {"gold coin", "platinum coin", "crystal coin"}

# Spells data/spells.json has never heard of, but which players do cast.
EXTRA_SPELL_NAMES = {"exori kor": "Sap Strength", "exori moe": "Expose Weakness"}

# Two casts of a spell further apart than this were not one after the other in
# any useful sense: the player was walking, looting or saving it.
MAX_CAST_GAP_S = 60.0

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
    path = SPELLS_JSON
    if not path.exists():
        return {}
    with open(path) as f:
        spells = json.load(f)
    return {s["words"]: s["name"] for s in spells if s.get("words") and s.get("name")}


def load_item_value_overrides() -> dict[str, int]:
    """{lowercase item name: unit price} the user typed into the loot table.

    The wiki's npcvalue is missing for plenty of drops and wrong for a few, so
    the report lets it be edited; the edit is kept here rather than in
    data/items.json, which `tibiai enrich-items` rewrites wholesale.
    """
    if not ITEM_VALUES.exists():
        return {}
    try:
        with open(ITEM_VALUES) as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for name, value in raw.items():
        try:
            out[str(name).strip().lower()] = int(value)
        except (TypeError, ValueError):
            continue
    return out


def _load_item_facts() -> dict[str, dict]:
    """{lowercase item name: {stackable, npcvalue, custom_value}} for the report.

    Loot rows store the canonical name lowercased (`_normalize_item` does that),
    while items.json keeps the wiki's Title Case, so the key is lowered here.
    `stackable` and `npcvalue` are absent until `tibiai enrich-items` has run.

    A user override from `load_item_value_overrides` replaces npcvalue and sets
    `custom_value`, and can name an item items.json has never heard of.
    """
    facts: dict[str, dict] = {}
    if ITEMS_JSON.exists():
        with open(ITEMS_JSON) as f:
            items = json.load(f)
        for it in items:
            name = (it.get("name") or "").strip().lower()
            if name:
                facts[name] = {"stackable": it.get("stackable"),
                               "npcvalue": it.get("npcvalue"),
                               "custom_value": False}
    for name, value in load_item_value_overrides().items():
        fact = facts.setdefault(name, {"stackable": None, "npcvalue": None})
        fact["npcvalue"] = value
        fact["custom_value"] = True
    return facts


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
    path = output_dir(stem) / "entity_map.json"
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

    ``skip`` marks a hit that landed on a frame where the log window turned over
    completely, so lines may have been lost around it — see
    ``damage_summary.load_skipped_frames``.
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
    # Absent for a hunt whose damage stage predates the column — _bool_col
    # falls back to all-False rather than breaking the browser.
    skips     = _bool_col("skip")
    crit, bounty, prey, exposed = (
        _bool_col("critical"), _bool_col("is_bounty"),
        _bool_col("is_prey"), _bool_col("is_exposed"),
    )

    rows = []
    for i in range(len(df)):
        mparts = [
            label for label, flag in (
                ("crit", crit[i]), ("bounty", bounty[i]),
                ("prey", prey[i]), ("exposed", exposed[i]),
            ) if flag
        ]
        rows.append({
            "frame": frames[i], "game_time": game_time[i], "player": players[i],
            "creature": creatures[i], "source": sources[i], "amount": amounts[i],
            "damage_id": dmg_ids[i], "kill": kills[i],
            "mods": ", ".join(mparts) or "—",
            "skip": skips[i],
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


def _clock_seconds(game_time) -> float | None:
    """'14:48:13' → seconds since midnight."""
    try:
        h, m, s = (int(x) for x in str(game_time).split(":"))
    except ValueError:
        return None
    return float(h * 3600 + m * 60 + s)


def _cast_gaps(casts: pd.DataFrame) -> list[dict]:
    """Seconds since the previous cast, for one player's casts of one spell.

    The video timestamp is the finer clock but says when a line was *read*:
    after a full scroll a page of old lines is read off one frame, sometimes for
    the second time. The log's own HH:MM:SS doesn't have that problem, so it
    orders the casts, drops the re-read ones (nothing can be cast twice within a
    second), and replaces the video's gap wherever the two disagree by more than
    rounding explains. Of several casts read off one frame only the newest can
    have been cast just then, so the others have no video time at all.
    """
    df = casts.sort_values("frame")
    start = df["clock"].iloc[0]
    # A hunt that runs past midnight.
    clock = df["clock"].where(df["clock"] >= start - 43200, df["clock"] + 86400)
    df = df.assign(clock=clock).drop_duplicates("clock").sort_values("clock")
    t = df["t"].where(~df["frame"].duplicated(keep="last"))
    by_video, by_clock = t.diff(), df["clock"].diff()
    gaps = by_video.where((by_video - by_clock).abs() <= 1.5, by_clock)
    return [{"v": round(float(v), 2), "f": int(f)}
            for v, f in zip(gaps.iloc[1:], df["frame"].iloc[1:], strict=True)]


def build_cast_intervals(stem: str, player: str | None = None) -> dict:
    """Time between consecutive casts of the same spell, one row per spell.

    Casts come from the spell log rather than from damage events, which miss the
    casts that hit nothing — merging two gaps into one — and every healing or
    support spell. Runes are the exception: using one says nothing in Local
    Chat, so theirs come from the damage they dealt.

    Rune-making spells ("adori …", "adevo …") are left out: they are cast in
    bursts between fights, and share their name with the rune.

    Gaps over ``MAX_CAST_GAP_S`` are not plotted or averaged, only counted
    (``over``). For a spell with a cooldown near that limit what remains is the
    fast end of its gaps, so the count matters there.
    """
    names = {**EXTRA_SPELL_NAMES, **_load_spell_name_map()}
    disp = _player_display_map(stem)
    parts = []

    path = output_dir(stem) / "spell_log.json"
    if path.exists():
        with open(path) as f:
            log = json.load(f)
        # Anything else a player says lands in the same log.
        parts.append(pd.DataFrame([
            (e["player"], e["spell"], names[e["spell"]], e["frame"],
             e["timestamp"], e.get("game_time"))
            for e in log
            if e.get("player") and e.get("spell") in names
            and not e["spell"].startswith("ad")
        ], columns=["player", "words", "source", "frame", "timestamp", "game_time"]))

    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        df = db.load_damage(conn, vid) if vid is not None else pd.DataFrame()
    finally:
        conn.close()
    if not df.empty:
        runes = df[df["source"].fillna("").str.lower().isin(DAMAGE_RUNES)
                   & df["player"].notna()]
        runes = runes.drop_duplicates(["player", "damage_id", "source"])
        parts.append(pd.DataFrame({
            "player": runes["player"].map(lambda p: disp.get(p, p)), "words": None,
            "source": runes["source"].str.title(), "frame": runes["frame"],
            "timestamp": runes["timestamp"], "game_time": runes["game_time"],
        }))

    if not parts:
        return {"ready": False, "reason": "no spell log for this video"}
    parts = [p for p in parts if not p.empty]
    out = {"ready": True, "player": player, "max_gap": MAX_CAST_GAP_S, "rows": []}
    if not parts:
        return out

    casts = pd.concat(parts, ignore_index=True)
    # The display name is title-cased, the chat has it as the game spells it.
    casts["player"] = casts["player"].str.lower()
    if player:
        casts = casts[casts["player"] == player.lower()]
    casts = casts.assign(t=casts["timestamp"].map(_video_seconds),
                         clock=casts["game_time"].map(_clock_seconds))
    casts = casts.dropna(subset=["t", "clock"])

    for source, spell in casts.groupby("source"):
        gaps = [g for _, own in spell.groupby("player") for g in _cast_gaps(own)]
        points = [g for g in gaps if g["v"] <= MAX_CAST_GAP_S]
        if not points:
            continue
        values = pd.Series([g["v"] for g in points])
        words = spell["words"].iloc[0]
        out["rows"].append({
            "source": source,
            "words": words if isinstance(words, str) else None,
            "n": len(points), "over": len(gaps) - len(points),
            "mean": float(values.mean()), "median": float(values.median()),
            "box": _box(values), "points": points,
        })
    out["rows"].sort(key=lambda r: r["mean"])
    return out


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


# Sample floors for the crit-rate charts, in attacks. A ratio over a handful of
# rolls is noise: at 10% crit, 50 rolls still carry a ±4pp standard error, which
# is as wide as the differences we are looking for — below these counts the row
# is reported but kept off the chart.
MIN_CREATURE_ATTACKS = 50
MIN_SPELL_CASTS = 50

# One attack = one damage_id's worth of damage from one player through one
# source. damage_id is a frame, bar one case: Death Echo's delayed strike takes
# the id of the cast it came from, so a cast and its echo are one attack and its
# repeated crit counts once. Source is in the key because a frame can hold two
# attacks from the same player (a rune landing on the same frame as a melee
# swing), and those are two separate rolls.
_ATTACK_KEY = ["player", "damage_id", "source"]


def build_crit_rates(stem: str, player: str | None = None) -> dict:
    """Critical-hit ratios for one player, per creature and per spell.

    A critical is rolled once per *attack*, not per creature the attack hit, so
    both charts count over attacks (see ``_ATTACK_KEY``) — never over damage
    instances, which would count one area spell's roll as many and weight the
    ratio by how crowded the screen was.

    * ``spells`` — crit casts over casts. This is the character's crit chance as
      the spell rolls it: a cast counts as critical if any of its hits was.
    * ``creatures`` — crit attacks over attacks that landed on that creature. An
      attack counts once per creature *species* it hit, however many individuals
      of it took damage, and counts as critical when its hits on that species
      were. What separates one creature from another at all is Low Blow, which
      adds its own roll on its charmed creature: that creature then reads above
      the character's own crit chance, and ``low_crits`` splits the share the
      charm caused out of the bar instead of hiding it.

    ``low_only`` does the same job on the spell rows: crit casts whose only
    critical hits were Low Blow's, i.e. the charm's doing rather than the base
    roll's.

    Rows below ``MIN_CREATURE_ATTACKS`` / ``MIN_SPELL_CASTS`` come back with
    ``enough: False`` — reported in the table, kept off the bars.

    What is excluded from the rolls, and why: proc-charm rows (see
    ``CRIT_CHARMS``) are the charm's own damage instance and never crit, and
    ``damage reflection`` is a passive counter-hit that rolls nothing — across
    every hunt in the DB not one reflection row is critical, and for a knight it
    is roughly half the damage rows, so leaving either in would drag every rate
    towards zero. Unattributed attacks stay in the per-creature rolls (the crit
    flag is read off the same log line as the damage, so it is known even when
    the source is not) and are dropped from the per-spell rolls, which have no
    spell to attribute them to.

    Known bias, shared with the charm rates: hits at or under
    ``damage_summary.MIN_DAMAGE`` never reach the DB, and a proc charm that
    killed swallows the log line of the real hit behind it. Either can cost an
    attack its only surviving row on a creature, so the rolls run slightly short.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        df = db.load_damage(conn, vid)
    finally:
        conn.close()

    zero = {"attacks": 0, "attack_crits": 0, "attack_rate": None,
            "casts": 0, "cast_crits": 0, "cast_rate": None}
    empty = {"ready": True, "player": player, "creatures": [], "spells": [],
             "overall": zero, "min_creature_attacks": MIN_CREATURE_ATTACKS,
             "min_spell_casts": MIN_SPELL_CASTS}
    if df.empty:
        return empty

    disp = _player_display_map(stem)
    df = df.copy()
    df["player"] = [disp.get(p, p) for p in df["player"].tolist()]
    if player:
        df = df[df["player"] == player]
    if df.empty:
        return empty

    df["words"] = df["source"]
    df = _apply_spell_names(df, _load_spell_name_map())

    tags = df["charms"].map(_split_charms) if "charms" in df.columns else pd.Series(
        [[]] * len(df), index=df.index)
    is_proc = tags.map(lambda cs: any(c not in CRIT_CHARMS for c in cs))
    is_reflect = df["source"].fillna("").str.lower() == REFLECT_SOURCE
    df["crit"] = _as_bool(df["critical"]) if "critical" in df.columns else False
    df["low"] = tags.map(lambda cs: "low blow charm" in cs)
    # A critical hit that Low Blow did not tag is the base roll landing.
    df["base_crit"] = df["crit"] & ~df["low"]

    rows = df[~is_proc & ~is_reflect]
    if rows.empty:
        return empty

    # One row per (attack, creature species): the rolls the creature chart reads.
    per_creature = rows.groupby(_ATTACK_KEY + ["creature"], dropna=False).agg(
        crit=("crit", "max"), low=("low", "max"), hits=("crit", "size"),
    ).reset_index()

    creatures = []
    for creature, grp in per_creature[per_creature["creature"].notna()].groupby("creature"):
        attacks = int(len(grp))
        crits = int(grp["crit"].sum())
        creatures.append({
            "name": str(creature),
            "attacks": attacks,
            "hits": int(grp["hits"].sum()),
            "crits": crits,
            "low_crits": int(grp["low"].sum()),
            "rate": crits / attacks if attacks else None,
            "enough": attacks >= MIN_CREATURE_ATTACKS,
        })

    sourced = rows[rows["source"].map(lambda s: not _is_unknown(s))]
    casts = sourced.groupby(_ATTACK_KEY, dropna=False).agg(
        crit=("crit", "max"), base_crit=("base_crit", "max"),
        hits=("crit", "size"), words=("words", "first"),
    ).reset_index()

    spells = []
    for source, grp in casts.groupby("source"):
        n = int(len(grp))
        crits = int(grp["crit"].sum())
        words = grp["words"].iloc[0]
        spells.append({
            "source": str(source),
            # None for runes, whose "incantation" is just the item name again.
            "words": None if pd.isna(words) or str(words).lower() == str(source).lower()
                     else str(words),
            "casts": n,
            "hits": int(grp["hits"].sum()),
            "crits": crits,
            "low_only": int((grp["crit"] & ~grp["base_crit"]).sum()),
            "rate": crits / n if n else None,
            "enough": n >= MIN_SPELL_CASTS,
        })

    # Highest ratio first in both charts; the sample floor already keeps the
    # rows a lucky handful of rolls would otherwise put on top out of the bars.
    creatures.sort(key=lambda r: (r["rate"] or 0), reverse=True)
    spells.sort(key=lambda r: (r["rate"] or 0), reverse=True)

    # Each chart's reference line is the pooled rate in *its* own unit. The
    # creature chart's rolls are (attack, creature) pairs, so its average is the
    # crit share across those pairs, not across attacks — an attack that spanned
    # five species is five rolls on that chart and has to weigh as five here too.
    n_pairs, n_casts = int(len(per_creature)), int(len(casts))
    n_pair_crits, n_cast_crits = int(per_creature["crit"].sum()), int(casts["crit"].sum())
    return {
        "ready": True,
        "player": player,
        "creatures": creatures,
        "spells": spells,
        "overall": {
            "attacks": n_pairs, "attack_crits": n_pair_crits,
            "attack_rate": n_pair_crits / n_pairs if n_pairs else None,
            "casts": n_casts, "cast_crits": n_cast_crits,
            "cast_rate": n_cast_crits / n_casts if n_casts else None,
        },
        "min_creature_attacks": MIN_CREATURE_ATTACKS,
        "min_spell_casts": MIN_SPELL_CASTS,
    }


# A box drawn over a handful of points is a decoration, not a summary — under
# this many values the spread is shown as bare dots.
MIN_BOX_N = 5


def _box(values: pd.Series) -> dict | None:
    """Five-number summary with Tukey whiskers (1.5·IQR, clamped to real data)."""
    if len(values) < MIN_BOX_N:
        return None
    q1, med, q3 = (float(values.quantile(q)) for q in (0.25, 0.5, 0.75))
    iqr = q3 - q1
    inner = values[(values >= q1 - 1.5 * iqr) & (values <= q3 + 1.5 * iqr)]
    return {
        "q1": q1, "med": med, "q3": q3,
        "lo": float(inner.min()) if len(inner) else float(values.min()),
        "hi": float(inner.max()) if len(inner) else float(values.max()),
    }


def build_damage_spread(stem: str, player: str | None = None) -> dict:
    """Per-spell damage distributions, as points plus a box summary.

    Two views of the same filtered rows:

    * ``hits`` — one point per damage instance. A spell that struck seven
      creatures contributes seven points, so this is the per-creature roll.
    * ``events`` — one point per damage event (a ``damage_id``, i.e. one cast),
      the sum of what that cast dealt across every creature it hit.

    What is filtered out, and why it would otherwise distort the shape:

    * unattributed rows and ``damage reflection`` — not a spell we cast;
    * proc-charm rows (see ``CRIT_CHARMS``) — the charm's own damage instance,
      a separate roll that has nothing to do with the spell's own numbers;
    * for ``hits`` only, Death Echo's delayed strike — a deterministic half of
      the impact rather than a roll of its own, so plotting it would just
      duplicate every point at half scale and split the distribution in two.
      ``events`` keeps it: it shares the cast's damage_id, so it sums into that
      cast's point, which is what a cast of Death Echo actually delivers;
    * for ``hits`` only, killing blows — the log records the damage the creature
      actually took, so a kill is capped at its remaining HP and lands in a long
      low tail that is an artefact of the creature dying, not of the spell.
      Event sums keep their kills: a cast is one roll, and dropping every cast
      that happened to finish something off would cut most of the strong ones.

    Points carry the flags the chart colours by: ``c`` for a critical hit, ``l``
    for a Low Blow hit and ``s`` for a Savage Blow one. Both charms only ever
    tag crits, so each is a subset of ``c``, and they never tag the same hit —
    a creature carries one or the other. An event counts as critical / Low Blow
    / Savage Blow if any of its hits was.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        df = db.load_damage(conn, vid)
    finally:
        conn.close()

    empty = {"ready": True, "player": player, "hits": [], "events": []}
    if df.empty:
        return empty

    disp = _player_display_map(stem)
    df = df.copy()
    df["player"] = [disp.get(p, p) for p in df["player"].tolist()]
    if player:
        df = df[df["player"] == player]
    if df.empty:
        return empty

    # Keep the incantation before the display name overwrites it — the chart's
    # tooltip names the spell both ways ("Fierce Berserk" / "exori gran").
    df["words"] = df["source"]
    df = _apply_spell_names(df, _load_spell_name_map())

    tags = df["charms"].map(_split_charms) if "charms" in df.columns else pd.Series(
        [[]] * len(df), index=df.index)
    is_proc = tags.map(lambda cs: any(c not in CRIT_CHARMS for c in cs))
    is_reflect = df["source"].fillna("").str.lower() == REFLECT_SOURCE
    df["crit"] = _as_bool(df["critical"]) if "critical" in df.columns else False
    df["low"] = tags.map(lambda cs: "low blow charm" in cs)
    df["savage"] = tags.map(lambda cs: "savage blow charm" in cs)
    df["killed"] = _as_bool(df["kill"]) if "kill" in df.columns else False
    df["echo"] = (_as_bool(df["is_echo"]) if "is_echo" in df.columns
                  else pd.Series(False, index=df.index))

    spells = df[df["source"].map(lambda s: not _is_unknown(s)) & ~is_reflect & ~is_proc]
    if spells.empty:
        return empty

    hits = spells[~spells["killed"] & ~spells["echo"]]
    events = spells.groupby(["player", "damage_id", "source"], dropna=False).agg(
        amount=("amount", "sum"), hits=("amount", "size"),
        crit=("crit", "max"), low=("low", "max"), savage=("savage", "max"),
        frame=("frame", "first"),
        creature=("creature", "first"), creatures=("creature", "nunique"),
        words=("words", "first"),
    ).reset_index()

    def _series(sub: pd.DataFrame, kind: str) -> list[dict]:
        out = []
        for source, grp in sub.groupby("source"):
            pts = [{
                "v": int(v), "c": bool(c), "l": bool(lo), "s": bool(s), "f": int(f),
                "n": None if n is None or (isinstance(n, float) and pd.isna(n)) else str(n),
            } for v, c, lo, s, f, n in zip(
                grp["amount"], grp["crit"], grp["low"], grp["savage"], grp["frame"],
                grp["creature"], strict=True)]
            if kind == "events":
                # A cast that spanned several creatures has no single creature to
                # name in the tooltip; it reports its hit count instead.
                for p, h, nc in zip(pts, grp["hits"], grp["creatures"], strict=True):
                    p["h"] = int(h)
                    if int(nc) > 1:
                        p["n"] = None
            words = grp["words"].iloc[0]
            out.append({
                "source": str(source),
                # None for runes, whose "incantation" is just the item name again.
                "words": None if pd.isna(words) or str(words).lower() == str(source).lower()
                         else str(words),
                "n": len(pts),
                "crits": int(grp["crit"].sum()),
                "lows": int(grp["low"].sum()),
                "savages": int(grp["savage"].sum()),
                # Always present, even when there are too few points for a box —
                # it is what the charts sort on.
                "median": float(grp["amount"].median()),
                "box": _box(grp["amount"].astype(float)),
                "points": pts,
            })
        # Hardest-hitting spell first. Each view sorts on its own median, so the
        # two charts can disagree: a spell that hits many creatures for little
        # ranks low per hit and high per cast, which is the point of showing both.
        out.sort(key=lambda r: r["median"], reverse=True)
        return out

    return {
        "ready": True,
        "player": player,
        "hits": _series(hits, "hits"),
        "events": _series(events, "events"),
    }


def build_creature_healing(stem: str) -> dict:
    """Per-creature self-heal distributions, as points plus a box summary.

    One row per creature that healed itself during the hunt, shaped like the
    damage spread's rows so both charts share a layout. There is no player
    dimension: nobody casts these, the creature does, and the interesting
    question is how big a chunk each species heals back at a time.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB",
                    "rows": []}
        df = db.load_healing(conn, vid)
    finally:
        conn.close()

    rows = []
    for creature, grp in df.groupby("creature", dropna=True):
        amounts = grp["amount"].astype(float)
        rows.append({
            "creature": str(creature),
            "n": int(len(grp)),
            "total": int(grp["amount"].sum()),
            "median": float(amounts.median()),
            "box": _box(amounts),
            "points": [{"v": int(v), "f": int(f), "t": None if pd.isna(t) else str(t)}
                       for v, f, t in zip(grp["amount"], grp["frame"],
                                          grp["game_time"], strict=True)],
        })
    # Biggest healer first, same ordering rule as the damage spread.
    rows.sort(key=lambda r: r["median"], reverse=True)
    return {"ready": True, "rows": rows}


def build_creature_mana_drain(stem: str) -> dict:
    """Per-creature mana-drain distributions, shaped like the healing rows.

    The other half of what a creature costs us: not damage taken but mana taken,
    which for a mana-hungry character is the same thing one step removed.

    One row per creature *and* player: what a species drains per hit is a roll
    against the target, so two characters standing in the same pack can read
    differently, and averaging them would hide exactly that. The creature's own
    boxes stay side by side — rows are ordered by the creature's overall median,
    then by the player's within it.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB",
                    "rows": []}
        df = db.load_mana_drain(conn, vid)
    finally:
        conn.close()

    if df.empty:
        return {"ready": True, "rows": []}

    disp = _player_display_map(stem)
    df = df.copy()
    df["player"] = [disp.get(p, p) if isinstance(p, str) else "(unknown)"
                    for p in df["player"].tolist()]
    by_creature = df.groupby("creature", dropna=True)["amount"].median()

    rows = []
    for (creature, player), grp in df.groupby(["creature", "player"], dropna=True):
        amounts = grp["amount"].astype(float)
        rows.append({
            "creature": str(creature),
            "player": str(player),
            "n": int(len(grp)),
            "total": int(grp["amount"].sum()),
            "median": float(amounts.median()),
            "box": _box(amounts),
            "points": [{"v": int(v), "f": int(f), "t": None if pd.isna(t) else str(t)}
                       for v, f, t in zip(grp["amount"], grp["frame"],
                                          grp["game_time"], strict=True)],
        })
    rows.sort(key=lambda r: (float(by_creature[r["creature"]]), r["median"]),
              reverse=True)
    return {"ready": True, "rows": rows}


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


def build_summaries() -> dict[str, dict]:
    """Headline numbers for every hunt in the DB, keyed by video stem.

    Counts the same hits as ``build_report``: those whose player is known.
    Players and creatures are listed by damage, most first.
    """
    conn = db.connect()
    try:
        hunts = conn.execute("SELECT id, stem, t_start, t_end, duration_s FROM videos").fetchall()
        rows  = conn.execute(
            "SELECT video_id, player, creature, SUM(amount) AS damage, "
            "COALESCE(SUM(kill), 0) AS kills FROM damage "
            "WHERE player IS NOT NULL GROUP BY video_id, player, creature"
        ).fetchall()
    finally:
        conn.close()

    by_hunt: dict[int, list] = {}
    for r in rows:
        by_hunt.setdefault(r["video_id"], []).append(r)

    def totals(hits: list, key: str, disp: dict[str, str]) -> list[dict]:
        acc: dict[str, dict] = {}
        for r in hits:
            if (who := r[key]) is None:
                continue
            t = acc.setdefault(who, {"name": disp.get(who, who), "damage": 0, "kills": 0})
            t["damage"] += int(r["damage"])
            t["kills"]  += int(r["kills"])
        return sorted(acc.values(), key=lambda t: -t["damage"])

    out = {}
    for h in hunts:
        if not (hits := by_hunt.get(h["id"])):
            continue
        out[h["stem"]] = {
            "t_start":    h["t_start"],
            "t_end":      h["t_end"],
            "duration_s": h["duration_s"],
            "damage":     int(sum(r["damage"] for r in hits)),
            "kills":      int(sum(r["kills"] for r in hits)),
            "players":    totals(hits, "player", _player_display_map(h["stem"])),
            "creatures":  totals(hits, "creature", {}),
        }
    return out


def _moments(df: pd.DataFrame) -> pd.Series:
    """Number each run of hits that count as one blow by a pack.

    A run is one species hitting one player on consecutive messages of the log:
    any other message in between, whatever it says, starts a new one. So does a
    new video frame or game second.
    """
    same = pd.to_numeric(df["log_pos"]).astype(float).diff().eq(1)
    for col in ("frame", "game_time", "creature", "player"):
        values = df[col].fillna("")
        same &= values.eq(values.shift())
    return (~same).cumsum()


def build_damage_taken(stem: str, player: str) -> dict:
    """What each creature did to one player, counted two ways.

    A pack often lands several hits at once. ``split`` counts every log line;
    ``grouped`` adds up each run of consecutive ones (see ``_moments``). Totals
    are the same either way.

    ``creature`` is None on the row of damage the log names no attacker for.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB", "rows": []}
        df = db.load_damage_taken(conn, vid)
        seconds = conn.execute("SELECT duration_s FROM videos WHERE id = ?", (vid,)).fetchone()[0]
    finally:
        conn.close()

    disp = _player_display_map(stem)
    df["moment"] = _moments(df)
    df = df[df["player"].map(lambda p: disp.get(p, p)) == player]

    def stats(amounts: pd.Series) -> dict:
        return {"hits": int(len(amounts)), "avg": float(amounts.mean()), "max": int(amounts.max())}

    rows = []
    for creature, grp in df.groupby("creature", dropna=False):
        rows.append({
            "creature": None if pd.isna(creature) else str(creature),
            "total":    int(grp["amount"].sum()),
            "split":    stats(grp["amount"]),
            "grouped":  stats(grp.groupby("moment")["amount"].sum()),
        })
    rows.sort(key=lambda r: (r["creature"] is None, -r["total"]))
    return {"ready": True, "duration_s": seconds, "rows": rows}


def build_taken_instances(stem: str) -> dict:
    """Every hit on a player, for the creature side of the damage browser.

    ``creature`` is None where the log names no attacker. Rows sharing a
    ``moment`` are the ones to join up (see ``_moments``).
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB", "rows": []}
        df = db.load_damage_taken(conn, vid)
    finally:
        conn.close()
    disp = _player_display_map(stem)
    df["moment"] = _moments(df)
    cols = ["frame", "game_time", "creature", "player", "amount", "moment"]
    # As objects, so that a missing creature can be None and not NaN.
    values = df[cols].astype(object).where(df[cols].notna(), None).values.tolist()
    rows = [dict(zip(cols, v, strict=True)) for v in values]
    for r in rows:
        r["player"] = disp.get(r["player"], r["player"])
    return {"ready": True, "rows": rows, "count": len(rows)}


# Kills in a steady hunt come well under half a minute apart.
IDLE_SECONDS = 30.0


def build_kill_timeline(stem: str, duration_s: float | None = None) -> dict:
    """When each creature died, in seconds into the video, and the lulls between.

    ``idle`` holds every stretch of IDLE_SECONDS or more without a kill, the
    ones before the first and after the last included. Counts the same kills as
    ``build_summaries``.
    """
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT d.frame, d.timestamp, d.creature FROM damage d "
            "JOIN videos v ON v.id = d.video_id "
            "WHERE v.stem = ? AND d.kill = 1 AND d.player IS NOT NULL "
            "AND d.creature IS NOT NULL ORDER BY d.frame", (stem,)
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return {"fps": None, "duration_s": duration_s, "kills": [], "idle": []}

    kills = [{"t": _video_seconds(r["timestamp"]), "creature": r["creature"]} for r in rows]
    last  = kills[-1]["t"]
    end   = max(duration_s or 0.0, last)
    edges = [0.0, *(k["t"] for k in kills), end]
    return {
        "fps":        rows[-1]["frame"] / last if last else None,
        "duration_s": end,
        "kills":      kills,
        "idle":       [{"start": a, "end": b} for a, b in itertools.pairwise(edges)
                       if b - a >= IDLE_SECONDS],
    }


def _video_seconds(timestamp: str) -> float:
    """"38:32.17" → 2312.17"""
    total = 0.0
    for part in timestamp.split(":"):
        total = total * 60 + float(part)
    return total


def build_loot_summary(stem: str) -> dict:
    """Per-creature item drops: how often each item drops, and how much of it.

    Counts are summed per kill before anything else. Tibia splits a large coin
    stack across several entries of one loot message ("100 gold coins, 11 gold
    coins"), and that is one drop of 111 rather than two drops averaging 55.

    Two averages, because they answer different questions. ``avg_per_drop``
    divides by the kills that actually dropped the item — the stack size you
    see when it lands. ``avg_per_kill`` divides by every kill of that creature,
    counting the empty ones, which is the figure that scales to loot per hour.
    They coincide only for an item that drops every time.

    ``min``/``max`` are filled for stackable items — the ones that can drop in
    quantity, so a range means something. A non-stackable always drops singly
    and its range would be a column of 1s. Stackability comes from items.json,
    so an item the wiki does not know (an OCR misread, say) gets no range.

    ``value_per_kill`` prices the loot at what an NPC pays (``npcvalue``) and
    divides by kills. Items with no recorded npcvalue count as zero and are
    tallied in ``unpriced`` so the figure can be read with that in mind. A price
    the user typed in overrides the wiki's and is flagged ``custom_value``.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB",
                    "rows": []}
        df = db.load_loot(conn, vid)
    finally:
        conn.close()

    if df.empty:
        return {"ready": True, "rows": [], "kills": 0}

    df = df.copy()
    df["count"] = pd.to_numeric(df["count"], errors="coerce")
    df = df.dropna(subset=["creature", "item", "loot_id"])
    if df.empty:
        return {"ready": True, "rows": [], "kills": 0}

    # One row per (kill, item): a split stack is a single drop.
    per_kill = (df.groupby(["creature", "loot_id", "item"], dropna=True)["count"]
                  .sum().reset_index())
    kills_by_creature = df.groupby("creature")["loot_id"].nunique()

    facts = _load_item_facts()

    rows = []
    for creature, grp in per_kill.groupby("creature", dropna=True):
        kills = int(kills_by_creature.get(creature, 0))
        if kills <= 0:
            continue
        items, unpriced = [], 0
        for item, sub in grp.groupby("item", dropna=True):
            counts   = sub["count"].astype(float)
            key      = str(item).strip().lower()
            fact     = facts.get(key, {})
            npcvalue = fact.get("npcvalue")
            total    = int(counts.sum())
            if not npcvalue:
                unpriced += 1
            items.append({
                "item":         str(item),
                "is_coin":      key in COIN_ITEMS,
                "stackable":    bool(fact.get("stackable")),
                "drops":        int(len(sub)),
                "drop_rate":    float(len(sub) / kills),
                "total":        total,
                "avg_per_drop": float(counts.mean()),
                "avg_per_kill": float(total / kills),
                "min":          int(counts.min()) if fact.get("stackable") else None,
                "max":          int(counts.max()) if fact.get("stackable") else None,
                "npcvalue":     int(npcvalue) if npcvalue else None,
                "custom_value": bool(fact.get("custom_value")),
                "value_total":  int(total * npcvalue) if npcvalue else 0,
            })
        # Most reliable drops first; it reads like a loot table that way.
        items.sort(key=lambda r: (-r["drop_rate"], -r["total"], r["item"]))
        value_total = sum(i["value_total"] for i in items)
        rows.append({
            "creature":       str(creature),
            "kills":          kills,
            "items":          items,
            "value_total":    value_total,
            "value_per_kill": float(value_total / kills),
            "unpriced":       unpriced,
        })

    rows.sort(key=lambda r: -r["kills"])
    return {"ready": True, "rows": rows, "kills": int(df["loot_id"].nunique())}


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
