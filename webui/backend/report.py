"""
Battle-report data builder for the webui.

Queries the global stats DB (lib/db.py) for one video's damage + loot rows and
returns a JSON-serialisable report dict. All the subtle aggregation logic
(crit-rate rules, charm-proc math, elemental correction, attribution) is ported
from the old battle_analysis.py HTML generator — only the presentation changed:
this returns plain data for the Svelte frontend to render.

build_report(stem, start=None, end=None) accepts an optional frame window; every
aggregate honours it except `timeline`, which always spans the full hunt so the
brush has full context.
"""

from __future__ import annotations

import json
from pathlib import Path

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
_MODIFIER_CHARMS = frozenset({"low blow charm", "savage blow charm"})
TYPE_LABEL = {"spell": "Spell", "rune": "Rune", "unknown": "Unknown", "creature": "Creature"}
_TIMELINE_BINS = 80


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
        if s.lower() in DAMAGE_RUNES:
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


# ---------------------------------------------------------------------------
# Ported predicates / filters
# ---------------------------------------------------------------------------

def _is_unknown(name) -> bool:
    if not isinstance(name, str):
        return True
    n = name.strip()
    return n == "" or n == "(unknown)"


def _source_type(name, words) -> str:
    for v in (words, name):
        if isinstance(v, str) and v.strip().lower() in DAMAGE_RUNES:
            return "rune"
    return "spell"


def _as_bool(series: pd.Series) -> pd.Series:
    """DB stores bools as 0/1 ints; CSV re-reads may give strings — normalise."""
    return series.map(lambda v: str(v).strip().lower() in ("true", "1", "1.0"))


def _filter_damage(df: pd.DataFrame) -> pd.DataFrame:
    mask = (
        ~df["source"].apply(_is_unknown)
        & ~_as_bool(df["kill"])
        & df["charms"].isna()
    )
    return df[mask].copy()


def _has_proc_charm(charm_field) -> bool:
    if not isinstance(charm_field, str):
        return False
    return any(c.strip().lower() not in _MODIFIER_CHARMS for c in charm_field.split(","))


def _filter_targets(df: pd.DataFrame) -> pd.DataFrame:
    """Rows that count as a 'target hit' for per-cast target counts.

    Unlike `_filter_damage` (clean damage numbers), a kill is still a hit and
    modifier charms (low/savage blow) are just normal hits, so both are kept.
    Only separate proc-charm rows (Divine Wrath, Wound, …) are dropped — they
    are extra damage on a creature the cast already hit and would double-count
    it. This makes casts × avg-targets reconcile with the attribution counts.
    """
    mask = ~df["source"].apply(_is_unknown) & ~df["charms"].apply(_has_proc_charm)
    return df[mask].copy()


def _crit_hits(df: pd.DataFrame) -> pd.DataFrame:
    mask = ~_as_bool(df["kill"]) & ~df["charms"].apply(_has_proc_charm)
    out = df[mask].copy()
    out["critical"] = _as_bool(out["critical"])
    return out


def _words_map(data: pd.DataFrame) -> dict:
    if "source_words" not in data.columns:
        return {}
    return data.drop_duplicates("source").set_index("source")["source_words"].to_dict()


def _agg_stats(data: pd.DataFrame, by: str, col: str) -> pd.DataFrame:
    stats = (data.groupby(by)[col]
             .agg(count="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)
    return stats


def _mods(r: pd.Series) -> str:
    parts = []
    if bool(r.get("critical")):   parts.append("crit")
    if bool(r.get("is_bounty")):  parts.append("bounty")
    if bool(r.get("is_prey")):    parts.append("prey")
    if bool(r.get("is_exposed")): parts.append("exposed")
    return ", ".join(parts) or "—"


def _spell_label(name: str, words: str, mean: float, std: float) -> str:
    stats = f"({mean:.0f} ± {std:.0f})"
    if words and words != name:
        return f"{name} ({words}) {stats}"
    return f"{name} {stats}"


# ---------------------------------------------------------------------------
# Distribution (box-plot) series — raw values + per-point meta for Plotly
# ---------------------------------------------------------------------------

def _dist_per_source(pdf: pd.DataFrame) -> dict | None:
    data = _filter_damage(pdf)
    if data.empty:
        return None
    wm = _words_map(data)
    stats = _agg_stats(data, "source", "amount")
    series = []
    for source in stats["source"]:
        s = stats[stats["source"] == source].iloc[0]
        rows = data[data["source"] == source]
        meta = [[r["creature"], int(r["frame"])] for _, r in rows.iterrows()]
        series.append({
            "label": _spell_label(source, wm.get(source, source), s["mean"], s["std"]),
            "values": [int(v) for v in rows["amount"].tolist()],
            "meta": meta,
        })
    return {"yaxis": "Damage", "meta_keys": ["Creature", "Frame"], "series": series}


def _dist_per_creature(pdf: pd.DataFrame, col: str = "amount") -> dict | None:
    data = _filter_damage(pdf)
    if col == "amount_elem_corrected":
        if col not in data.columns:
            return None
        data = data[data[col].notna()].copy()
    if data.empty:
        return None
    stats = _agg_stats(data, "creature", col)
    series = []
    for creature in stats["creature"]:
        s = stats[stats["creature"] == creature].iloc[0]
        rows = data[data["creature"] == creature]
        if col == "amount_elem_corrected":
            meta = [[creature, int(r["frame"]), _mods(r), int(r["amount"])]
                    for _, r in rows.iterrows()]
            keys = ["Creature", "Frame", "Modifiers", "Raw"]
        else:
            meta = [[creature, int(r["frame"]), _mods(r)] for _, r in rows.iterrows()]
            keys = ["Creature", "Frame", "Modifiers"]
        series.append({
            "label": f"{creature} ({s['mean']:.0f} ± {s['std']:.0f})",
            "values": [float(v) for v in rows[col].tolist()],
            "meta": meta,
        })
    yaxis = "Corrected damage" if col == "amount_elem_corrected" else "Damage"
    return {"yaxis": yaxis, "meta_keys": keys, "series": series}


def _dist_per_cast(pdf: pd.DataFrame, mode: str) -> dict | None:
    """mode: 'avg' (mean dmg/cast), 'total' (sum dmg/cast), 'targets' (hits/cast)."""
    data = _filter_targets(pdf) if mode == "targets" else _filter_damage(pdf)
    if data.empty:
        return None
    wm = _words_map(data)
    aggfn = {"avg": "mean", "total": "sum", "targets": "count"}[mode]
    per_cast = (data.groupby("damage_id")
                .agg(value=("amount", aggfn), source=("source", "first"), frame=("frame", "first"))
                .reset_index())
    stats = _agg_stats(per_cast, "source", "value")
    if mode == "targets":
        series = [{
            "label": source,
            "values": [int(v) for v in per_cast[per_cast["source"] == source]["value"].tolist()],
        } for source in stats["source"]]
        return {"kind": "histogram", "xaxis": "Targets hit", "yaxis": "% of casts",
                "series": series}

    label = {"avg": "average", "total": "total"}[mode]
    series = []
    for source in stats["source"]:
        s = stats[stats["source"] == source].iloc[0]
        rows = per_cast[per_cast["source"] == source]
        meta = [[int(r["damage_id"]), int(r["frame"])] for _, r in rows.iterrows()]
        series.append({
            "label": _spell_label(source, wm.get(source, source), s["mean"], s["std"]),
            "values": [float(v) for v in rows["value"].tolist()],
            "meta": meta,
        })
    return {"yaxis": f"{label.title()} damage / cast", "meta_keys": ["Cast ID", "Frame"],
            "series": series}


def _dist_targets_avg(pdf: pd.DataFrame) -> dict | None:
    """Bar chart: mean number of targets each spell/rune hits per cast."""
    data = _filter_targets(pdf)
    if data.empty:
        return None
    wm = _words_map(data)
    per_cast = (data.groupby("damage_id")
                .agg(value=("amount", "count"), source=("source", "first"))
                .reset_index())
    stats = _agg_stats(per_cast, "source", "value")  # sorted by mean desc
    series = []
    for source in stats["source"]:
        s = stats[stats["source"] == source].iloc[0]
        words = wm.get(source, source)
        label = f"{source} ({words})" if words and words != source else source
        series.append({
            "label": label,
            "values": [round(float(s["mean"]), 2)],
            "meta": [[int(s["count"])]],
        })
    return {"kind": "bar", "yaxis": "Avg targets / cast", "meta_keys": ["Casts"],
            "series": series}


# ---------------------------------------------------------------------------
# Bar-widget data (attribution / crit / charm)
# ---------------------------------------------------------------------------

def _attribution(df: pd.DataFrame) -> dict:
    tmp = df.copy()
    tmp["src"] = tmp["source"].where(~tmp["source"].apply(_is_unknown), other="unknown")
    wm = tmp.drop_duplicates("src").set_index("src")["source_words"].to_dict()
    items = []
    for src, grp in tmp.groupby("src"):
        t = "unknown" if src == "unknown" else _source_type(src, wm.get(src))
        items.append({"name": src, "type": t, "count": int(grp["damage_id"].nunique())})
    items.sort(key=lambda x: -x["count"])
    total = sum(i["count"] for i in items) or 1
    for i in items:
        i["pct"] = i["count"] / total * 100
    return {"items": items, "total": total}


def _crit_rows(crit_df: pd.DataFrame, by: str, kind: str,
               require_sourced: bool) -> list | None:
    data = crit_df[~crit_df["source"].apply(_is_unknown)] if require_sourced else crit_df
    if data.empty:
        return None
    wm = _words_map(data)
    grp = (data.groupby(by)["critical"].agg(rate="mean", count="count")
           .reset_index().sort_values("rate", ascending=False))
    if grp.empty:
        return None
    rows = []
    for _, r in grp.iterrows():
        name = r[by]
        t = "creature" if kind == "creature" else _source_type(name, wm.get(name))
        rows.append({"name": name, "type": t, "rate": float(r["rate"]),
                     "count": int(r["count"])})
    return rows


def _charm_procs(df: pd.DataFrame) -> list | None:
    items = []
    for charm in df.loc[df["charms"].notna(), "charms"].unique():
        proc = _has_proc_charm(charm)
        for creature in df.loc[df["charms"] == charm, "creature"].dropna().unique():
            d = df[df["creature"] == creature]
            base = d[~d["charms"].apply(_has_proc_charm)]
            if proc:
                num = int((d["charms"] == charm).sum())
                kills = int((d["charms"].apply(_has_proc_charm) & _as_bool(d["kill"])).sum())
                denom, unit = len(base) + kills, "hits"
            else:
                num = int(d.loc[d["charms"] == charm, "damage_id"].nunique())
                denom, unit = int(base["damage_id"].nunique()), "casts"
            if num and denom:
                items.append({"charm": charm.replace(" charm", "").title(),
                              "creature": creature, "num": num, "denom": denom,
                              "unit": unit, "rate": num / denom})
    if not items:
        return None
    items.sort(key=lambda x: -x["rate"])
    return items


# ---------------------------------------------------------------------------
# Tiles / recovery
# ---------------------------------------------------------------------------

def _duration_min(df: pd.DataFrame) -> float:
    meta = db._time_meta(df)
    secs = meta.get("duration_s")
    return (secs / 60.0) if secs else 0.0


def _player_tiles(df: pd.DataFrame) -> list[dict]:
    hits = len(df)
    known = df[~df["source"].apply(_is_unknown)]
    filt = _filter_damage(df)
    crit_df = _crit_hits(df)
    total_dmg = int(df["amount"].sum())
    mins = _duration_min(df)
    return [
        {"k": "damage instances", "v": f"{hits:,}"},
        {"k": "total damage", "v": f"{total_dmg:,}"},
        {"k": "dps", "v": f"{total_dmg / (mins * 60):,.0f}" if mins else "—"},
        {"k": "attributed", "v": f"{len(known) / hits * 100:.1f}%" if hits else "—"},
        {"k": "casts", "v": f"{int(df['damage_id'].nunique()):,}"},
        {"k": "crit rate", "v": f"{crit_df['critical'].mean() * 100:.1f}%" if len(crit_df) else "—"},
        {"k": "sources used", "v": f"{filt['source'].nunique()}"},
    ]


def _recovery(df: pd.DataFrame) -> dict:
    hp = int(df["recovery_hp"].fillna(0).sum()) if "recovery_hp" in df else 0
    mana = int(df["recovery_mana"].fillna(0).sum()) if "recovery_mana" in df else 0
    mins = _duration_min(df) or 0
    return {
        "hp_total": hp, "mana_total": mana,
        "hp_per_min": round(hp / mins, 1) if mins else 0,
        "mana_per_min": round(mana / mins, 1) if mins else 0,
    }


# ---------------------------------------------------------------------------
# Overview / timeline / kills (party-level, new)
# ---------------------------------------------------------------------------

def _overview(df: pd.DataFrame, players: list[str]) -> dict:
    total_dmg = int(df["amount"].sum())
    mins = _duration_min(df)
    kills = int(_as_bool(df["kill"]).sum())
    tiles = [
        {"k": "total damage", "v": f"{total_dmg:,}"},
        {"k": "party dps", "v": f"{total_dmg / (mins * 60):,.0f}" if mins else "—"},
        {"k": "casts", "v": f"{int(df['damage_id'].nunique()):,}"},
        {"k": "kills", "v": f"{kills:,}"},
        {"k": "players", "v": f"{len(players)}"},
    ]
    by_player = df.groupby("player")["amount"].sum()
    share = [{"player": p, "damage": int(by_player.get(p, 0)),
              "pct": (by_player.get(p, 0) / total_dmg * 100) if total_dmg else 0}
             for p in players]
    share.sort(key=lambda x: -x["damage"])
    return {"tiles": tiles, "damage_share": share}


def _timeline(df: pd.DataFrame, players: list[str], disp: dict) -> dict:
    """Damage binned by frame across the full hunt, one series per player.

    x is frame (numeric) so a Plotly range selection maps straight to the
    endpoint's start/end frame window; game_time rides along as hover text.
    """
    if df.empty:
        return {"bins": [], "series": []}
    fmin, fmax = int(df["frame"].min()), int(df["frame"].max())
    span = max(fmax - fmin, 1)
    nbins = min(_TIMELINE_BINS, span)
    width = span / nbins
    edges = [fmin + int(i * width) for i in range(nbins + 1)]
    centers = [(edges[i] + edges[i + 1]) // 2 for i in range(nbins)]

    # game_time label nearest each bin center
    gt = df.dropna(subset=["game_time"]).sort_values("frame")
    labels = []
    for c in centers:
        near = gt[gt["frame"] <= c]
        labels.append(str(near["game_time"].iloc[-1]) if not near.empty
                      else (str(gt["game_time"].iloc[0]) if not gt.empty else ""))

    bucket = pd.cut(df["frame"], bins=edges, labels=False, include_lowest=True)
    series = []
    for raw in players:
        sub = df[df["player"] == raw]
        b = bucket[sub.index]
        sums = sub.groupby(b)["amount"].sum()
        series.append({
            "player": disp.get(raw, raw),
            "values": [int(sums.get(i, 0)) for i in range(nbins)],
        })
    return {"frames": centers, "labels": labels, "fmin": fmin, "fmax": fmax,
            "series": series}


def _kills(df: pd.DataFrame) -> dict:
    kdf = df[_as_bool(df["kill"])]
    per_creature = (kdf["creature"].value_counts()
                    .reset_index().values.tolist())
    return {"per_creature": [{"creature": c, "kills": int(n)} for c, n in per_creature]}


# ---------------------------------------------------------------------------
# Loot
# ---------------------------------------------------------------------------

def _loot(loot_df: pd.DataFrame) -> list:
    if loot_df is None or loot_df.empty:
        return []
    kills_per_creature = loot_df.drop_duplicates("loot_id")["creature"].value_counts()
    out = []
    for creature, kills in kills_per_creature.items():
        rows = loot_df[loot_df["creature"] == creature]
        agg = (rows.groupby("item")
               .agg(drops=("loot_id", "nunique"), avg_count=("count", "mean"),
                    total=("count", "sum"))
               .reset_index())
        agg["drop_rate"] = agg["drops"] / kills
        agg = agg.sort_values(["drop_rate", "total"], ascending=False)
        items = [{"item": r["item"], "drops": int(r["drops"]),
                  "drop_rate": float(r["drop_rate"]), "avg_count": float(r["avg_count"]),
                  "total": int(r["total"])}
                 for _, r in agg.iterrows()]
        out.append({"creature": creature, "kills": int(kills), "items": items})
    return out


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def _build_player(raw: str, name: str, sub: pd.DataFrame) -> dict:
    crit_df = _crit_hits(sub)
    return {
        "raw": raw, "name": name, "hits": len(sub),
        "tiles": _player_tiles(sub),
        "recovery": _recovery(sub),
        "attribution": _attribution(sub),
        "crit_source": _crit_rows(crit_df, "source", "source", require_sourced=True),
        "crit_creature": _crit_rows(crit_df, "creature", "creature", require_sourced=False),
        "charm_procs": _charm_procs(sub),
        "dist": {
            "src_all": _dist_per_source(sub),
            "cast_avg": _dist_per_cast(sub, "avg"),
            "cast_total": _dist_per_cast(sub, "total"),
            "targets": _dist_per_cast(sub, "targets"),
            "targets_avg": _dist_targets_avg(sub),
            "creature_all": _dist_per_creature(sub, "amount"),
            "elem": _dist_per_creature(sub, "amount_elem_corrected"),
        },
    }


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


def build_report(stem: str, start: int | None = None,
                 end: int | None = None) -> dict:
    """Return the full report dict for one video, optionally frame-windowed."""
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        full = db.load_damage(conn, vid)                       # full hunt (timeline)
        df = db.load_damage(conn, vid, start, end)             # windowed (aggregates)
        loot_df = db.load_loot(conn, vid)
    finally:
        conn.close()

    if df.empty:
        return {"ready": False, "reason": "no damage rows in the selected range"}

    name_map = _load_spell_name_map()
    disp = _player_display_map(stem)
    for frame_df in (full, df):
        frame_df["source_words"] = frame_df["source"]
    full = _apply_spell_names(full, name_map)
    df = _apply_spell_names(df, name_map)

    raw_players = list(df["player"].dropna().unique())
    raw_players.sort(key=lambda p: (p != "you", p))          # 'you' first
    players = [_build_player(raw, disp.get(raw, raw), df[df["player"] == raw].copy())
               for raw in raw_players]

    meta_full = db._time_meta(full)
    meta_win = db._time_meta(df)
    windowed = start is not None or end is not None

    return {
        "ready": True,
        "meta": {
            "stem": stem,
            "title": f"Hunt Analysis — {stem}",
            "t_start": meta_win.get("t_start", "?"),
            "t_end": meta_win.get("t_end", "?"),
            "duration_s": meta_win.get("duration_s"),
            "full_t_start": meta_full.get("t_start", "?"),
            "full_t_end": meta_full.get("t_end", "?"),
            "fmin": int(full["frame"].min()),
            "fmax": int(full["frame"].max()),
            "windowed": windowed,
            "window": {"start": start, "end": end},
            "n_players": len(players),
        },
        "overview": _overview(df, raw_players),
        "timeline": _timeline(full, raw_players, disp),
        "kills": _kills(df),
        "players": players,
        "loot": _loot(loot_df),
    }
