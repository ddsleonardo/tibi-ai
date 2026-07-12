"""
Generate a character-specific battle-analysis dashboard from damage.csv.

Usage:
    python battle_analysis.py <video_path> [--output-dir output/<video>/]

Writes output/<video>/battle_analysis/summary.html:

  * one column per player, shown side by side
  * per-player stat tiles, damage attribution, and critical-hit rates
    (styled CSS bars with hover tooltips)
  * per-player detailed distribution plots rendered with Plotly (box +
    all points, full per-point hover: damage, creature, frame, modifiers)
    for damage per source, damage per cast (average/total), targets per
    cast, damage per creature, and elemental-corrected damage per creature
  * a global loot section

Styled to match the tibi-ai combat-log look (warm paper/ink, monospace
data, spell=blue / rune=amber / unknown=gray, light + dark themes).
Plotly is loaded from its CDN (needs network to view).
"""

import argparse
import html as _html
import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower",
    "thunderstorm", "sudden death",
}

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"

# Categorical colours (dataviz palette) — distinct hues per box trace,
# harmonised with the spell/rune/creature accents used elsewhere.
COLORWAY = ["#2a78d6", "#1baf7a", "#eda100", "#008300",
            "#4a3aa7", "#e34948", "#e87ba4", "#eb6834", "#6da7ec", "#c98500"]

TYPE_LABEL = {"spell": "Spell", "rune": "Rune", "unknown": "Unknown", "creature": "Creature"}


# ---------------------------------------------------------------------------
# Spell name mapping
# ---------------------------------------------------------------------------

def _load_spell_name_map(spells_path: Path) -> dict[str, str]:
    """Return {words: name} from spells.json. Empty dict if file missing."""
    if not spells_path.exists():
        return {}
    with open(spells_path) as f:
        spells = json.load(f)
    return {s["words"]: s["name"] for s in spells if s.get("words") and s.get("name")}


def _apply_spell_names(df: pd.DataFrame, spell_name_map: dict[str, str]) -> pd.DataFrame:
    """Replace spell words in the source column with their proper spell names."""
    if not spell_name_map:
        return df
    df = df.copy()

    def _map(s):
        if not isinstance(s, str):
            return s
        if s in spell_name_map:
            return spell_name_map[s]
        if s.lower() in DAMAGE_RUNES:
            return s.title()
        return s

    df["source"] = df["source"].apply(_map)
    return df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _duration_str(start: str, end: str) -> str:
    def to_sec(t: str) -> int:
        parts = t.split(":")
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        return int(parts[0]) * 60 + int(parts[1])
    delta = to_sec(end) - to_sec(start)
    if delta < 0:
        delta += 86400
    h, rem = divmod(delta, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m}m {s}s" if h else f"{m}m {s}s"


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


def _filter_damage(df: pd.DataFrame) -> pd.DataFrame:
    mask = (
        ~df["source"].apply(_is_unknown) &
        ~df["kill"].astype(bool) &
        df["charms"].isna()
    )
    return df[mask].copy()


# Charms that are per-cast modifiers on the base hit — low/savage blow mark the
# base crit hit itself, they are not separate proc-damage rows. Rows carrying
# only these are still normal attack hits and must count toward crit rate.
_MODIFIER_CHARMS = frozenset({"low blow charm", "savage blow charm"})


def _has_proc_charm(charm_field) -> bool:
    """True if the row is a separate charm-proc hit (e.g. zap/freeze) — not a
    normal attack hit, so excluded from crit rate. Rows with no charm, or only
    per-cast-modifier charms (low/savage blow), return False."""
    if not isinstance(charm_field, str):
        return False
    return any(c.strip().lower() not in _MODIFIER_CHARMS for c in charm_field.split(","))


def _crit_hits(df: pd.DataFrame) -> pd.DataFrame:
    """Base attack hits eligible for crit rate: non-kill, excluding separate
    charm-proc rows but KEEPING low/savage-blow-modified crits (which are the
    crit hits themselves — filtering them out would zero the crit rate)."""
    mask = ~df["kill"].astype(bool) & ~df["charms"].apply(_has_proc_charm)
    out = df[mask].copy()
    out["critical"] = out["critical"].astype(bool)
    return out


def _words_map(data: pd.DataFrame) -> dict:
    if "source_words" not in data.columns:
        return {}
    return (data.drop_duplicates("source").set_index("source")["source_words"].to_dict())


def _spell_label(name: str, words: str, mean: float, std: float) -> str:
    stats = f"({mean:.0f} ± {std:.0f})"
    if words and words != name:
        return f"{name} ({words})<br>{stats}"
    return f"{name}<br>{stats}"


def _mods(r: pd.Series) -> str:
    parts = []
    if r.get("critical"):   parts.append("crit")
    if r.get("is_bounty"):  parts.append("bounty")
    if r.get("is_prey"):    parts.append("prey")
    if r.get("is_exposed"): parts.append("exposed")
    return ", ".join(parts) or "—"


# ---------------------------------------------------------------------------
# Plotly figures (detailed distributions)
# ---------------------------------------------------------------------------

def _theme_fig(fig: go.Figure, yaxis_title: str, height: int) -> go.Figure:
    """Theme a figure neutrally so it reads on both light and dark surfaces."""
    fig.update_layout(
        showlegend=False, colorway=COLORWAY,
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#8a8a8a", family="ui-monospace, SFMono-Regular, Menlo, monospace", size=11),
        margin=dict(l=52, r=14, t=8, b=118), height=height,
        hoverlabel=dict(font_family="ui-monospace, monospace", font_size=12),
        xaxis=dict(tickangle=-35, gridcolor="rgba(128,128,128,0.14)", zeroline=False,
                   linecolor="rgba(128,128,128,0.30)"),
        yaxis=dict(title=yaxis_title, gridcolor="rgba(128,128,128,0.14)", zeroline=False,
                   linecolor="rgba(128,128,128,0.30)"),
    )
    return fig


def _box_fig(series: list[tuple], yaxis_title: str, height: int = 380) -> go.Figure:
    fig = go.Figure()
    for label, values, customdata, ht in series:
        fig.add_trace(go.Box(
            y=values, name=label, boxpoints="all", jitter=0.5, pointpos=0, width=0.5,
            customdata=customdata, hovertemplate=ht,
            marker=dict(size=3, opacity=0.4), line=dict(width=1.3),
        ))
    return _theme_fig(fig, yaxis_title, height)


def _fig_html(fig: go.Figure) -> str:
    return fig.to_html(full_html=False, include_plotlyjs=False, default_width="100%",
                       config={"responsive": True, "displayModeBar": False})


def _plot_card(title: str, note: str, fig: go.Figure) -> str:
    return (f'<div class="card"><h2>{_html.escape(title)}</h2>'
            f'<p class="cnote">{_html.escape(note)}</p>{_fig_html(fig)}</div>')


def _agg_stats(data: pd.DataFrame, by: str, col: str) -> pd.DataFrame:
    stats = (data.groupby(by)[col]
             .agg(count="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)
    return stats


def _plot_damage_per_creature(pdf: pd.DataFrame) -> str | None:
    data = _filter_damage(pdf)
    if data.empty:
        return None
    stats = _agg_stats(data, "creature", "amount")
    ht = ("Damage: <b>%{y}</b><br>Creature: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}<br>Modifiers: %{customdata[2]}<extra></extra>")
    series = []
    for creature in stats["creature"]:
        s = stats[stats["creature"] == creature].iloc[0]
        rows = data[data["creature"] == creature]
        cd = [[creature, int(r["frame"]), _mods(r)] for _, r in rows.iterrows()]
        series.append((f"{creature}<br>({s['mean']:.0f} ± {s['std']:.0f})",
                       rows["amount"].tolist(), cd, ht))
    return _plot_card("Damage per creature · all instances",
                      "Every individual hit. Box = quartiles, whiskers = 1.5·IQR, points = each hit.",
                      _box_fig(series, "Damage"))


def _plot_damage_per_source(pdf: pd.DataFrame) -> str | None:
    data = _filter_damage(pdf)
    if data.empty:
        return None
    wm = _words_map(data)
    stats = _agg_stats(data, "source", "amount")
    ht = ("Damage: <b>%{y}</b><br>Creature: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}<extra></extra>")
    series = []
    for source in stats["source"]:
        s = stats[stats["source"] == source].iloc[0]
        rows = data[data["source"] == source]
        cd = [[r["creature"], int(r["frame"])] for _, r in rows.iterrows()]
        series.append((_spell_label(source, wm.get(source, source), s["mean"], s["std"]),
                       rows["amount"].tolist(), cd, ht))
    return _plot_card("Damage per source · all instances",
                      "Every individual hit, per spell/rune.", _box_fig(series, "Damage"))


def _plot_per_cast(pdf: pd.DataFrame, mode: str) -> str | None:
    """mode: 'avg' (mean dmg/cast), 'total' (sum dmg/cast), 'targets' (hits/cast)."""
    data = _filter_damage(pdf)
    if data.empty:
        return None
    wm = _words_map(data)
    aggfn = {"avg": "mean", "total": "sum", "targets": "count"}[mode]
    per_cast = (data.groupby("damage_id")
                .agg(value=("amount", aggfn), source=("source", "first"), frame=("frame", "first"))
                .reset_index())
    stats = _agg_stats(per_cast, "source", "value")
    if mode == "targets":
        # Histogram of integer target counts (% of casts), like the old report.
        max_t = int(per_cast["value"].max()) if not per_cast.empty else 1
        fig = go.Figure()
        for source in stats["source"]:
            vals = per_cast[per_cast["source"] == source]["value"].tolist()
            fig.add_trace(go.Histogram(x=vals, name=source, opacity=0.75, histnorm="percent",
                                       xbins=dict(start=0.5, end=max_t + 0.5, size=1)))
        fig.update_layout(barmode="group")
        _theme_fig(fig, "% of casts", 340)
        fig.update_xaxes(title="Targets hit", dtick=1, tick0=1, tickangle=0)
        fig.update_layout(showlegend=True,
                          legend=dict(font=dict(size=10), bgcolor="rgba(0,0,0,0)"))
        return _plot_card("Targets hit per cast",
                          "Distribution of how many creatures each cast hit.", fig)

    label = {"avg": "average", "total": "total"}[mode]
    ht = (f"{label.title()} damage: <b>%{{y:.0f}}</b><br>Cast ID: %{{customdata[0]}}<br>"
          "Frame: %{customdata[1]}<extra></extra>")
    series = []
    for source in stats["source"]:
        s = stats[stats["source"] == source].iloc[0]
        rows = per_cast[per_cast["source"] == source]
        cd = [[int(r["damage_id"]), int(r["frame"])] for _, r in rows.iterrows()]
        series.append((_spell_label(source, wm.get(source, source), s["mean"], s["std"]),
                       rows["value"].tolist(), cd, ht))
    return _plot_card(f"Damage per source · per cast ({label})",
                      f"Each point is one cast, valued at its {label} damage across all targets hit.",
                      _box_fig(series, f"{label.title()} damage / cast"))


def _plot_elem_corrected(pdf: pd.DataFrame) -> str | None:
    if "amount_elem_corrected" not in pdf.columns:
        return None
    data = _filter_damage(pdf)
    data = data[data["amount_elem_corrected"].notna()].copy()
    if data.empty:
        return None
    stats = _agg_stats(data, "creature", "amount_elem_corrected")
    ht = ("Corrected: <b>%{y:.0f}</b><br>Raw: %{customdata[3]}<br>Creature: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}<br>Modifiers: %{customdata[2]}<extra></extra>")
    series = []
    for creature in stats["creature"]:
        s = stats[stats["creature"] == creature].iloc[0]
        rows = data[data["creature"] == creature]
        cd = [[creature, int(r["frame"]), _mods(r), int(r["amount"])] for _, r in rows.iterrows()]
        series.append((f"{creature}<br>({s['mean']:.0f} ± {s['std']:.0f})",
                       rows["amount_elem_corrected"].tolist(), cd, ht))
    return _plot_card("Elemental-corrected damage per creature",
                      "Each hit divided by the creature's resistance to the spell's element, so "
                      "creatures are comparable regardless of resistance. Unknown element/resistance excluded.",
                      _box_fig(series, "Corrected damage"))


# ---------------------------------------------------------------------------
# CSS-bar widgets (tiles / attribution / crit) rendered server-side
# ---------------------------------------------------------------------------

def _esc(s) -> str:
    return _html.escape(str(s))


def _bar_row(label, fill_type, width_pct, val_html, tip) -> str:
    from urllib.parse import quote
    return (f'<div class="row" data-tip="{quote(tip)}">'
            f'<div class="row-label" title="{_esc(label)}">{_esc(label)}</div>'
            f'<div class="track"><div class="fill {fill_type}" style="width:{width_pct:.2f}%"></div></div>'
            f'<div class="row-val">{val_html}</div></div>')


def _legend(types) -> str:
    if len(set(types)) <= 1:
        return ""
    seen = []
    for t in types:
        if t not in seen:
            seen.append(t)
    spans = "".join(f'<span><i class="sw {t}"></i>{TYPE_LABEL[t]}</span>' for t in seen)
    return f'<div class="legend">{spans}</div>'


def _attribution_card(df: pd.DataFrame) -> str:
    tmp = df.copy()
    tmp["src"] = tmp["source"].where(~tmp["source"].apply(_is_unknown), other="unknown")
    wm = tmp.drop_duplicates("src").set_index("src")["source_words"].to_dict()
    items = []
    for src, grp in tmp.groupby("src"):
        t = "unknown" if src == "unknown" else _source_type(src, wm.get(src))
        items.append({"name": src, "type": t, "count": int(len(grp))})
    items.sort(key=lambda x: -x["count"])
    total = sum(i["count"] for i in items)
    scale = max(i["count"] for i in items)
    rows = ""
    for i in items:
        pct = i["count"] / total * 100 if total else 0
        tip = (f"<b>{_esc(i['name'])}</b> · {TYPE_LABEL[i['type']]}<br>"
               f"{i['count']:,} hits · {pct:.1f}% of total")
        rows += _bar_row(i["name"], i["type"], i["count"] / scale * 100,
                         f"{i['count']:,}<span class='sub'>{pct:.1f}%</span>", tip)
    return (f'<div class="card"><h2>Damage attribution</h2>'
            f'<p class="cnote">Every damage instance tagged with its most likely source. '
            f'Runes are only attributable for the main character.</p>'
            f'<div class="chart">{rows}</div>{_legend([i["type"] for i in items])}</div>')


def _crit_card(crit_df: pd.DataFrame, by: str, kind: str, title: str, note: str,
               require_sourced: bool) -> str | None:
    data = crit_df[~crit_df["source"].apply(_is_unknown)] if require_sourced else crit_df
    if data.empty:
        return None
    wm = _words_map(data)
    grp = data.groupby(by)["critical"].agg(rate="mean", count="count").reset_index()
    grp = grp.sort_values("rate", ascending=False)
    if grp.empty:
        return None
    scale = max(grp["rate"].max(), 0.0001)
    rows = ""
    types = []
    for _, r in grp.iterrows():
        name = r[by]
        t = "creature" if kind == "creature" else _source_type(name, wm.get(name))
        types.append(t)
        tip = f"<b>{_esc(name)}</b><br>{r['rate'] * 100:.1f}% crit · n={int(r['count']):,}"
        rows += _bar_row(name, t, r["rate"] / scale * 100,
                         f"{r['rate'] * 100:.1f}%<span class='sub'>n={int(r['count']):,}</span>", tip)
    return (f'<div class="card"><h2>{_esc(title)}</h2><p class="cnote">{_esc(note)}</p>'
            f'<div class="chart">{rows}</div></div>')


def _charm_procs_card(df: pd.DataFrame) -> str | None:
    """Bar chart of charm proc RATE, computed per charm+creature pair.

    Each charm is bestiary-tied to one creature, so its rate must be taken over
    that creature's attacks only, not all damage instances.

    Hit-proc charms (overflux/zap/freeze/…) fire their own hit before the real
    attack, so a proc that lands the kill hides the real hit from the log:
        rate = charm hits / (base hits + charm hits that killed)
    where base hits = the player's non-proc-charm hits on that creature
    (untagged or low/savage-modified, kills included).

    Low/savage blow are per-cast crit modifiers (no separate hit, no hidden
    hit), so:  rate = distinct damage index with the charm / casts on that
    creature.
    """
    items = []
    for charm in df.loc[df["charms"].notna(), "charms"].unique():
        proc = _has_proc_charm(charm)
        for creature in df.loc[df["charms"] == charm, "creature"].dropna().unique():
            d = df[df["creature"] == creature]
            base = d[~d["charms"].apply(_has_proc_charm)]          # untagged + low/savage, incl kills
            if proc:
                num = int((d["charms"] == charm).sum())
                kills = int((d["charms"].apply(_has_proc_charm) & d["kill"].astype(bool)).sum())
                denom, unit = len(base) + kills, "hits"
            else:
                num = int(d.loc[d["charms"] == charm, "damage_id"].nunique())
                denom, unit = int(base["damage_id"].nunique()), "casts"
            if num and denom:
                items.append({"charm": charm, "creature": creature, "num": num,
                              "denom": denom, "unit": unit, "rate": num / denom})
    if not items:
        return None
    items.sort(key=lambda x: -x["rate"])
    scale = max(i["rate"] for i in items) or 1.0

    rows = ""
    for i in items:
        label = i["charm"].replace(" charm", "").title()
        tip = (f"<b>{_esc(label)}</b> <span class='muted'>on {_esc(i['creature'])}</span><br>"
               f"{i['rate'] * 100:.1f}% <span class='muted'>· {i['num']:,} / {i['denom']:,} {i['unit']}</span>")
        rows += _bar_row(label, "charm", i["rate"] / scale * 100,
                         f"{i['rate'] * 100:.1f}%<span class='sub'>{i['num']:,}/{i['denom']:,}</span>", tip)
    return (f'<div class="card"><h2>Charm proc rate</h2>'
            f'<p class="cnote">Per charm+creature (each charm is tied to one creature). '
            f'Hit-proc charms: charm hits ÷ (base hits + charm kills, adding back the real hits '
            f'hidden when the charm lands the kill). Low/savage blow: procs ÷ casts.</p>'
            f'<div class="chart">{rows}</div></div>')


def _tiles_html(df: pd.DataFrame) -> str:
    d = df.copy()
    d["critical"] = d["critical"].astype(bool)
    hits = len(d)
    known = d[~d["source"].apply(_is_unknown)]
    filt = _filter_damage(d)
    crit_df = _crit_hits(d)
    tiles = [
        ("damage instances", f"{hits:,}"),
        ("total damage", f"{int(d['amount'].sum()):,}"),
        ("attributed", f"{len(known) / hits * 100:.1f}%" if hits else "—"),
        ("casts", f"{int(d['damage_id'].nunique()):,}"),
        ("crit rate", f"{crit_df['critical'].mean() * 100:.1f}%" if len(crit_df) else "—"),
        ("sources used", f"{filt['source'].nunique()}"),
    ]
    cells = "".join(f'<div class="tile"><div class="n">{v}</div><div class="k">{k}</div></div>'
                    for k, v in tiles)
    return f'<div class="tiles">{cells}</div>'


# Fixed slot order — one grid row per slot, so the same metric lines up
# across every player column (top-aligned side by side).
SLOT_ORDER = ["tiles", "attribution", "crit_source", "crit_creature", "charm_procs",
              "src_all", "cast_avg", "cast_total", "targets", "creature_all", "elem"]


def build_player_slots(name: str, df: pd.DataFrame) -> dict[str, str | None]:
    """Return {slot: html_or_None} for one player, keyed by SLOT_ORDER."""
    df = df.copy()
    df["critical"] = df["critical"].astype(bool)
    crit_df = _crit_hits(df)
    return {
        "tiles": _tiles_html(df),
        "attribution": _attribution_card(df),
        "crit_source": _crit_card(crit_df, "source", "source", "Crit rate per source",
                                  "Share of hits that critically hit, per spell/rune. "
                                  "Includes low/savage-blow-modified crits; excludes kills and charm procs.",
                                  require_sourced=True),
        "crit_creature": _crit_card(crit_df, "creature", "creature", "Crit rate per creature",
                                    "Share of hits against each creature that critically hit. "
                                    "Includes low/savage-blow-modified crits; excludes kills and charm procs.",
                                    require_sourced=False),
        "charm_procs": _charm_procs_card(df),
        "src_all": _plot_damage_per_source(df),
        "cast_avg": _plot_per_cast(df, "avg"),
        "cast_total": _plot_per_cast(df, "total"),
        "targets": _plot_per_cast(df, "targets"),
        "creature_all": _plot_damage_per_creature(df),
        "elem": _plot_elem_corrected(df),
    }


def build_headbar(players: list[str], hits: dict[str, int]) -> str:
    """Sticky header row of player names, one cell per column (kept in sync with
    the grid columns), so names stay visible while scrolling."""
    cells = "".join(
        f'<div class="hcell"><span class="pname">{_esc(p)}</span>'
        f'<span class="phits">{hits[p]:,} hits</span></div>'
        for p in players)
    return f'<div class="headbar">{cells}</div>'


def build_grid_cells(players: list[str], slots_by_player: dict[str, dict]) -> str:
    """Lay out cells slot-major: one grid row per slot, one cell per player, so
    the same metric is top-aligned side by side. Skip a slot entirely if no
    player has it; emit an empty cell for a player missing a present slot."""
    cells = []
    for slot in SLOT_ORDER:
        if all(slots_by_player[p].get(slot) is None for p in players):
            continue
        for p in players:
            cells.append(slots_by_player[p].get(slot) or '<div class="empty-cell"></div>')
    return "".join(cells)


# ---------------------------------------------------------------------------
# Loot (global)
# ---------------------------------------------------------------------------

def build_loot_html(loot_df: pd.DataFrame | None) -> str:
    if loot_df is None or loot_df.empty:
        return ""
    kills_per_creature = loot_df.drop_duplicates("loot_id")["creature"].value_counts()
    cards = []
    for creature, kills in kills_per_creature.items():
        rows = loot_df[loot_df["creature"] == creature]
        agg = (rows.groupby("item")
               .agg(drops=("loot_id", "nunique"), avg_count=("count", "mean"),
                    total=("count", "sum"))
               .reset_index())
        agg["drop_rate"] = agg["drops"] / kills
        agg = agg.sort_values(["drop_rate", "total"], ascending=False)
        trs = "".join(
            f'<tr><td>{_esc(r["item"])}</td><td>{int(r["drops"])}</td>'
            f'<td>{r["drop_rate"] * 100:.1f}%</td><td>{r["avg_count"]:.2f}</td>'
            f'<td>{int(r["total"]):,}</td></tr>'
            for _, r in agg.iterrows())
        cards.append(
            f'<div class="card loot-card"><h2>{_esc(creature)} '
            f'<span class="kills">{int(kills)} kills</span></h2>'
            f'<div class="tbl-scroll"><table><thead><tr><th>item</th><th>drops</th>'
            f'<th>rate</th><th>avg</th><th>total</th></tr></thead><tbody>{trs}</tbody></table></div></div>')
    return (f'<div class="section-title">Loot · all kills</div>'
            f'<div class="loot-grid">{"".join(cards)}</div>')


# ---------------------------------------------------------------------------
# Page assembly
# ---------------------------------------------------------------------------

def build_dashboard(meta: dict, headbar_html: str, columns_html: str,
                    loot_html: str, n_players: int) -> str:
    return _PAGE_TEMPLATE.format(
        plotly_cdn=PLOTLY_CDN,
        title=_esc(meta["title"]),
        video=_esc(meta["video"]),
        t_start=_esc(meta["t_start"]), t_end=_esc(meta["t_end"]), duration=_esc(meta["duration"]),
        headbar=headbar_html, columns=columns_html, loot=loot_html, ncols=n_players,
    )


_PAGE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<script src="{plotly_cdn}" charset="utf-8"></script>
<style>
  :root {{
    --paper:#f4f2ec; --surface:#fbfaf6; --ink:#17150f; --ink-soft:#57544a;
    --ink-faint:#8f8b7e; --rule:#e2dfd4; --track:#eae7dd;
    --spell:#2a78d6; --rune:#eb6834; --unknown:#a9a496; --creature:#1baf7a; --charm:#4a3aa7;
    --shadow:0 1px 2px rgba(20,18,10,.05),0 4px 18px rgba(20,18,10,.05);
    --mono:ui-monospace,"SF Mono","SFMono-Regular","DejaVu Sans Mono",Menlo,Consolas,monospace;
    --sans:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  }}
  @media (prefers-color-scheme:dark){{:root{{
    --paper:#14140f; --surface:#1d1c16; --ink:#f3f1e8; --ink-soft:#b3af9f;
    --ink-faint:#7c786b; --rule:#2c2b23; --track:#26251d;
    --spell:#3987e5; --rune:#ef7a4b; --unknown:#6f6b5d; --creature:#199e70; --charm:#9085e9;
    --shadow:0 1px 2px rgba(0,0,0,.3),0 4px 20px rgba(0,0,0,.35);
  }}}}
  :root[data-theme="light"]{{
    --paper:#f4f2ec; --surface:#fbfaf6; --ink:#17150f; --ink-soft:#57544a;
    --ink-faint:#8f8b7e; --rule:#e2dfd4; --track:#eae7dd;
    --spell:#2a78d6; --rune:#eb6834; --unknown:#a9a496; --creature:#1baf7a; --charm:#4a3aa7;
    --shadow:0 1px 2px rgba(20,18,10,.05),0 4px 18px rgba(20,18,10,.05);
  }}
  :root[data-theme="dark"]{{
    --paper:#14140f; --surface:#1d1c16; --ink:#f3f1e8; --ink-soft:#b3af9f;
    --ink-faint:#7c786b; --rule:#2c2b23; --track:#26251d;
    --spell:#3987e5; --rune:#ef7a4b; --unknown:#6f6b5d; --creature:#199e70; --charm:#9085e9;
    --shadow:0 1px 2px rgba(0,0,0,.3),0 4px 20px rgba(0,0,0,.35);
  }}
  *{{box-sizing:border-box;}}
  body{{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);
    line-height:1.5;-webkit-font-smoothing:antialiased;}}
  .wrap{{max-width:1600px;margin:0 auto;padding:40px 24px 80px;}}

  .topbar{{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;}}
  .eyebrow{{font-family:var(--mono);font-size:12px;letter-spacing:.12em;text-transform:uppercase;
    color:var(--ink-faint);margin:0 0 10px;}}
  h1{{font-size:clamp(24px,3.4vw,34px);line-height:1.1;margin:0 0 8px;letter-spacing:-.02em;
    font-weight:650;text-wrap:balance;}}
  .meta{{font-family:var(--mono);font-size:13px;color:var(--ink-soft);margin:0;}}
  .theme-btn{{font-family:var(--mono);font-size:12px;color:var(--ink-soft);background:var(--surface);
    border:1px solid var(--rule);border-radius:8px;padding:7px 12px;cursor:pointer;white-space:nowrap;}}
  .theme-btn:hover{{color:var(--ink);}}

  /* sticky player-name header: stays visible while scrolling, aligned to columns */
  .headbar{{position:sticky;top:0;z-index:20;display:grid;
    grid-template-columns:repeat({ncols},minmax(0,1fr));gap:0 22px;
    margin-top:28px;padding:12px 0;background:var(--paper);
    border-bottom:2px solid var(--rule);box-shadow:0 8px 12px -8px rgba(0,0,0,.18);}}
  @media (max-width:900px){{.headbar{{grid-template-columns:repeat({ncols},minmax(0,1fr));
    gap:0 12px;padding:9px 0;}}}}
  .hcell{{display:flex;align-items:baseline;gap:10px;min-width:0;}}
  .pname{{font-size:19px;margin:0;letter-spacing:-.01em;font-weight:660;white-space:nowrap;
    overflow:hidden;text-overflow:ellipsis;}}
  .phits{{font-family:var(--mono);font-size:12px;color:var(--ink-faint);white-space:nowrap;}}

  /* slot-major grid: one row per metric, one cell per player, top-aligned */
  .columns{{display:grid;grid-template-columns:repeat({ncols},minmax(0,1fr));
    gap:18px 22px;margin-top:18px;align-items:start;}}
  @media (max-width:900px){{.columns{{grid-template-columns:1fr;}}}}
  .columns > *{{min-width:0;}}
  .empty-cell{{display:none;}}
  @media (min-width:901px){{.empty-cell{{display:block;}}}}

  .tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;}}
  .tile{{background:var(--surface);border:1px solid var(--rule);border-radius:12px;padding:14px 16px;
    box-shadow:var(--shadow);}}
  .tile .n{{font-family:var(--mono);font-size:22px;font-weight:600;font-variant-numeric:tabular-nums;
    letter-spacing:-.01em;line-height:1.1;}}
  .tile .k{{font-size:11px;color:var(--ink-faint);text-transform:uppercase;letter-spacing:.05em;margin-top:5px;}}

  .card{{background:var(--surface);border:1px solid var(--rule);border-radius:14px;
    padding:18px 20px 20px;box-shadow:var(--shadow);}}
  .card h2{{font-size:16px;margin:0 0 3px;letter-spacing:-.01em;font-weight:640;}}
  .card .cnote{{font-size:12px;color:var(--ink-faint);margin:0 0 14px;}}
  .js-plotly-plot{{width:100%!important;}}

  .chart{{display:grid;grid-template-columns:max-content 1fr max-content;gap:6px 10px;align-items:center;}}
  .row-label{{font-family:var(--mono);font-size:12px;text-align:right;color:var(--ink);
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:150px;}}
  .track{{position:relative;height:17px;background:var(--track);border-radius:5px;}}
  .fill{{position:absolute;left:0;top:0;bottom:0;border-radius:5px;min-width:3px;transition:filter .12s ease;}}
  .fill.spell{{background:var(--spell);}} .fill.rune{{background:var(--rune);}}
  .fill.unknown{{background:var(--unknown);}} .fill.creature{{background:var(--creature);}}
  .fill.charm{{background:var(--charm);}}
  .track:hover .fill{{filter:brightness(1.08) saturate(1.05);}}
  .row-val{{font-family:var(--mono);font-size:12px;font-variant-numeric:tabular-nums;
    color:var(--ink-soft);text-align:right;white-space:nowrap;}}
  .row-val .sub{{color:var(--ink-faint);font-size:10px;margin-left:5px;}}
  .row{{display:contents;}}

  .legend{{display:flex;gap:14px;flex-wrap:wrap;margin-top:16px;padding-top:12px;
    border-top:1px solid var(--rule);font-size:12px;color:var(--ink-soft);}}
  .legend span{{display:inline-flex;align-items:center;gap:6px;}}
  .sw{{width:11px;height:11px;border-radius:3px;}}
  .sw.spell{{background:var(--spell);}} .sw.rune{{background:var(--rune);}}
  .sw.unknown{{background:var(--unknown);}} .sw.creature{{background:var(--creature);}}
  .sw.charm{{background:var(--charm);}}

  .section-title{{font-family:var(--mono);font-size:12px;letter-spacing:.12em;text-transform:uppercase;
    color:var(--ink-faint);margin:52px 0 16px;padding-bottom:8px;border-bottom:1px solid var(--rule);}}
  .loot-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px;}}
  table{{border-collapse:collapse;width:100%;font-family:var(--mono);font-size:12px;}}
  th,td{{text-align:left;padding:5px 8px;border-bottom:1px solid var(--rule);white-space:nowrap;}}
  th{{color:var(--ink-faint);text-transform:uppercase;letter-spacing:.05em;font-size:10.5px;font-weight:600;}}
  td{{color:var(--ink-soft);font-variant-numeric:tabular-nums;}}
  td:first-child{{color:var(--ink);}}
  .loot-card .kills{{color:var(--ink-faint);font-weight:400;font-size:12px;font-family:var(--mono);}}
  .tbl-scroll{{overflow-x:auto;}}

  #tt{{position:fixed;z-index:50;pointer-events:none;opacity:0;background:var(--ink);color:var(--paper);
    font-family:var(--mono);font-size:12px;padding:8px 10px;border-radius:8px;max-width:260px;
    box-shadow:0 6px 22px rgba(0,0,0,.28);transition:opacity .1s ease;line-height:1.5;}}
  #tt .muted{{opacity:.7;}}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <p class="eyebrow">tibi-ai · battle analysis · {video}</p>
      <h1>{title}</h1>
      <p class="meta">{t_start} → {t_end}  ({duration})</p>
    </div>
    <button class="theme-btn" id="themeBtn" type="button">theme: auto</button>
  </div>

  {headbar}
  <div class="columns">{columns}</div>
  {loot}
</div>
<div id="tt"></div>

<script>
  const tt = document.getElementById("tt");
  document.querySelectorAll(".row[data-tip]").forEach(r=>{{
    const tip = decodeURIComponent(r.dataset.tip);
    const move = e=>{{
      tt.innerHTML = tip; tt.style.opacity = "1";
      const w = tt.offsetWidth || 240;
      tt.style.left = Math.min(e.clientX + 14, window.innerWidth - w - 12) + "px";
      tt.style.top  = Math.min(e.clientY + 16, window.innerHeight - tt.offsetHeight - 8) + "px";
    }};
    r.querySelectorAll(".row-label,.track,.row-val").forEach(el=>{{
      el.addEventListener("mousemove", move);
      el.addEventListener("mouseleave", ()=>tt.style.opacity="0");
    }});
  }});

  const btn = document.getElementById("themeBtn");
  let mode = "auto";
  btn.addEventListener("click", ()=>{{
    mode = mode === "auto" ? "light" : mode === "light" ? "dark" : "auto";
    if (mode === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", mode);
    btn.textContent = "theme: " + mode;
    window.dispatchEvent(new Event("resize"));  // let Plotly re-fit
  }});
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _player_display_map(output_dir: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    em_path = output_dir / "entity_map.json"
    if em_path.exists():
        with open(em_path) as f:
            em = json.load(f)
        you = em.get("_you")
        if you:
            mapping["you"] = str(you).title()
    return mapping


def main():
    parser = argparse.ArgumentParser(description="Character-specific battle-analysis dashboard")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    analysis_dir = output_dir / "battle_analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    csv_path = output_dir / "damage.csv"
    if not csv_path.exists():
        print(f"ERROR: {csv_path} not found. Run damage_summary.py first.")
        return
    df = pd.read_csv(csv_path)
    print(f"Loaded {len(df)} rows from damage.csv")

    spells_path = Path(__file__).parent / "spells.json"
    spell_name_map = _load_spell_name_map(spells_path)
    df["source_words"] = df["source"]
    df = _apply_spell_names(df, spell_name_map)
    if spell_name_map:
        print("Applied spell names from spells.json")

    disp = _player_display_map(output_dir)
    raw_order = list(df["player"].dropna().unique())
    raw_order.sort(key=lambda p: (p != "you", p))  # 'you' first, then alphabetical

    players = []
    hits = {}
    slots_by_player = {}
    for raw in raw_order:
        name = disp.get(raw, raw)
        sub = df[df["player"] == raw].copy()
        print(f"  {name}: {len(sub)} hits")
        players.append(name)
        hits[name] = len(sub)
        slots_by_player[name] = build_player_slots(name, sub)
    headbar = build_headbar(players, hits)
    grid_cells = build_grid_cells(players, slots_by_player)

    loot_csv_path = output_dir / "loot.csv"
    loot_df = pd.read_csv(loot_csv_path) if loot_csv_path.exists() else None
    if loot_df is not None:
        print(f"Loaded {len(loot_df)} rows from loot.csv")
    else:
        print("No loot.csv found — Loot section will be skipped.")

    game_times = df["game_time"].dropna()
    t_start = str(game_times.iloc[0]) if not game_times.empty else "?"
    t_end = str(game_times.iloc[-1]) if not game_times.empty else "?"
    duration = _duration_str(t_start, t_end) if t_start != "?" else "?"

    meta = {"title": f"Hunt Analysis — {video_name}", "video": video_name,
            "t_start": t_start, "t_end": t_end, "duration": duration}

    print("Building dashboard...")
    html = build_dashboard(meta, headbar, grid_cells, build_loot_html(loot_df), len(players))
    out_path = analysis_dir / "summary.html"
    out_path.write_text(html)
    print(f"Done → {out_path}  ({len(html) // 1024} KB)")


if __name__ == "__main__":
    main()
