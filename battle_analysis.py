"""
Generate battle analysis charts and a summary report from damage.csv.

Usage:
    python battle_analysis.py <video_path> [--output-dir output/<video>/]

Writes to output/<video>/battle_analysis/:
    summary.html
"""

import argparse
import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower",
    "thunderstorm", "sudden death",
}

# Charms that appear as modifiers on base hit rows (not separate proc hits).
_PER_CAST_CHARMS = frozenset(["low blow charm", "savage blow charm"])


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
    """Convert two HH:MM:SS game_time strings to a duration string."""
    def to_sec(t: str) -> int:
        parts = t.split(":")
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
        return int(parts[0]) * 60 + int(parts[1])
    delta = to_sec(end) - to_sec(start)
    if delta < 0:
        delta += 86400
    h, rem = divmod(delta, 3600)
    m, s   = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    return f"{m}m {s}s"


def _filter_damage(df: pd.DataFrame) -> pd.DataFrame:
    """Return rows suitable for damage analysis: sourced, non-kill, no charm procs."""
    mask = (
        df["source"].notna() &
        ~df["kill"].astype(bool) &
        df["charms"].isna()
    )
    return df[mask].copy()


def _html_table(df: pd.DataFrame) -> str:
    """Render a DataFrame as a styled HTML table."""
    th_style = "padding:6px 12px;text-align:left;border-bottom:2px solid #555;background:#2a2a2a;color:#ddd;"
    td_style = "padding:5px 12px;border-bottom:1px solid #333;color:#ccc;"
    rows = []
    rows.append(f'<table style="border-collapse:collapse;font-size:13px;margin:12px 0;">')
    rows.append("<thead><tr>" + "".join(f'<th style="{th_style}">{c}</th>' for c in df.columns) + "</tr></thead>")
    rows.append("<tbody>")
    for _, row in df.iterrows():
        rows.append("<tr>" + "".join(f'<td style="{td_style}">{v}</td>' for v in row) + "</tr>")
    rows.append("</tbody></table>")
    return "\n".join(rows)


def _spell_label(name: str, words: str, mean: float, std: float) -> str:
    """Format a spell series label, including original words if different from name."""
    stats = f"({mean:.0f} \u00b1 {std:.0f})"
    if words and words != name:
        return f"{name} ({words})<br>{stats}"
    return f"{name}<br>{stats}"


def _box_fig(
    data_by_name: list[tuple[str, list, list, str]],
    title: str,
) -> go.Figure:
    """Build a Plotly box figure.

    data_by_name entries: (label, y_values, customdata_rows, hovertemplate)
    customdata_rows: list of lists, one per point.
    """
    fig = go.Figure()
    for label, values, customdata, hovertemplate in data_by_name:
        fig.add_trace(go.Box(
            y=values,
            name=label,
            boxpoints="all",
            jitter=0.5,
            pointpos=1.8,
            width=0.4,
            customdata=customdata,
            hovertemplate=hovertemplate,
            marker=dict(opacity=0.35, size=4),
            line=dict(width=1.5),
        ))
    fig.update_layout(
        title=title,
        showlegend=False,
        plot_bgcolor="#1a1a1a",
        paper_bgcolor="#1a1a1a",
        font=dict(color="#ddd"),
        xaxis=dict(tickangle=-35, gridcolor="#333"),
        yaxis=dict(gridcolor="#333", title="Damage"),
        margin=dict(l=60, r=20, t=50, b=150),
        height=540,
    )
    return fig


def _bar_fig(
    traces: list[tuple[str, list, list, list, str]],
    title: str,
    yaxis_title: str = "Rate",
) -> go.Figure:
    """Build a grouped Plotly bar figure.

    traces entries: (series_name, x_vals, y_vals, customdata_rows, hovertemplate)
    """
    fig = go.Figure()
    for name, x_vals, y_vals, customdata, hovertemplate in traces:
        fig.add_trace(go.Bar(
            name=name,
            x=x_vals,
            y=y_vals,
            customdata=customdata,
            hovertemplate=hovertemplate,
        ))
    fig.update_layout(
        title=title,
        barmode="group",
        showlegend=len(traces) > 1,
        plot_bgcolor="#1a1a1a",
        paper_bgcolor="#1a1a1a",
        font=dict(color="#ddd"),
        xaxis=dict(tickangle=-35, gridcolor="#333"),
        yaxis=dict(gridcolor="#333", title=yaxis_title, tickformat=".0%"),
        margin=dict(l=60, r=20, t=50, b=150),
        height=400,
    )
    return fig


# ---------------------------------------------------------------------------
# Chart 1: Damage per creature (all instances)
# ---------------------------------------------------------------------------

def section_damage_per_creature(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html)."""
    data = _filter_damage(df)
    if data.empty:
        return "<p>No data.</p>", ""

    stats = (data.groupby("creature")["amount"]
             .agg(count="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)

    def _mods(r: pd.Series) -> str:
        parts = []
        if r.get("critical"):   parts.append("crit")
        if r.get("is_bounty"):  parts.append("bounty")
        if r.get("is_prey"):    parts.append("prey")
        if r.get("is_exposed"): parts.append("exposed")
        return ", ".join(parts) or "\u2014"

    ordered = stats["creature"].tolist()
    data_by_name = []
    ht = ("Damage: <b>%{y}</b><br>"
          "Creature: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}<br>"
          "Modifiers: %{customdata[2]}"
          "<extra></extra>")
    for creature in ordered:
        srow = stats[stats["creature"] == creature].iloc[0]
        label = f"{creature}<br>({srow['mean']:.0f} \u00b1 {srow['std']:.0f})"
        rows = data[data["creature"] == creature]
        values = rows["amount"].tolist()
        cd = [[creature, int(r["frame"]), _mods(r)] for _, r in rows.iterrows()]
        data_by_name.append((label, values, cd, ht))

    fig = _box_fig(data_by_name, "Damage Dealt per Creature (all instances)")
    plot_html = fig.to_html(include_plotlyjs="cdn", full_html=False)

    tbl = stats.copy()
    for col in ["mean", "median", "std", "min", "max"]:
        tbl[col] = tbl[col].round(1)
    tbl = tbl.rename(columns={"count": "hits"})
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 2: Damage per spell (all instances)
# ---------------------------------------------------------------------------

def section_damage_per_spell_all(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html)."""
    data = _filter_damage(df)
    if data.empty:
        return "<p>No data.</p>", ""

    # Build source → original words map (if source_words column present)
    words_map: dict[str, str] = {}
    if "source_words" in data.columns:
        words_map = (data[["source", "source_words"]]
                     .drop_duplicates("source")
                     .set_index("source")["source_words"]
                     .to_dict())

    stats = (data.groupby("source")["amount"]
             .agg(count="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)

    # min/max creature per spell
    min_idx = data.groupby("source")["amount"].idxmin()
    max_idx = data.groupby("source")["amount"].idxmax()
    min_creature = data.loc[min_idx, ["source", "creature"]].set_index("source")["creature"]
    max_creature = data.loc[max_idx, ["source", "creature"]].set_index("source")["creature"]
    stats["min_creature"] = stats["source"].map(min_creature)
    stats["max_creature"] = stats["source"].map(max_creature)

    ordered = stats["source"].tolist()
    data_by_name = []
    ht = ("Damage: <b>%{y}</b><br>"
          "Creature: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}"
          "<extra></extra>")
    for source in ordered:
        srow = stats[stats["source"] == source].iloc[0]
        label = _spell_label(source, words_map.get(source, source), srow["mean"], srow["std"])
        rows = data[data["source"] == source]
        values = rows["amount"].tolist()
        cd = [[r["creature"], int(r["frame"])] for _, r in rows.iterrows()]
        data_by_name.append((label, values, cd, ht))

    fig = _box_fig(data_by_name, "Damage Dealt per Spell (all instances)")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats[["source", "count", "mean", "median", "std", "min", "max", "min_creature", "max_creature"]].copy()
    for col in ["mean", "median", "std", "min", "max"]:
        tbl[col] = tbl[col].round(1)
    tbl = tbl.rename(columns={"count": "hits"})
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 3: Damage per spell (damage_id average)
# ---------------------------------------------------------------------------

def section_damage_per_spell_per_cast(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html)."""
    data = _filter_damage(df)
    if data.empty:
        return "<p>No data.</p>", ""

    # Build source → original words map
    words_map: dict[str, str] = {}
    if "source_words" in data.columns:
        words_map = (data[["source", "source_words"]]
                     .drop_duplicates("source")
                     .set_index("source")["source_words"]
                     .to_dict())

    # Per damage_id: mean amount, first source, first frame
    per_cast = (data.groupby("damage_id")
                .agg(amount=("amount", "mean"), source=("source", "first"), frame=("frame", "first"))
                .reset_index())
    per_cast = per_cast[per_cast["source"].notna()]

    stats = (per_cast.groupby("source")["amount"]
             .agg(damage_ids="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)

    ordered = stats["source"].tolist()
    data_by_name = []
    ht = ("Avg Damage: <b>%{y:.1f}</b><br>"
          "Cast ID: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}"
          "<extra></extra>")
    for source in ordered:
        srow = stats[stats["source"] == source].iloc[0]
        label = _spell_label(source, words_map.get(source, source), srow["mean"], srow["std"])
        rows = per_cast[per_cast["source"] == source]
        values = rows["amount"].tolist()
        cd = [[int(r["damage_id"]), int(r["frame"])] for _, r in rows.iterrows()]
        data_by_name.append((label, values, cd, ht))

    fig = _box_fig(data_by_name, "Damage Dealt per Spell (per cast average)")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats[["source", "damage_ids", "mean", "median", "std", "min", "max"]].copy()
    for col in ["mean", "median", "std", "min", "max"]:
        tbl[col] = tbl[col].round(1)
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 3b: Damage per spell (damage_id total)
# ---------------------------------------------------------------------------

def section_damage_per_spell_per_cast_total(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html)."""
    data = _filter_damage(df)
    if data.empty:
        return "<p>No data.</p>", ""

    words_map: dict[str, str] = {}
    if "source_words" in data.columns:
        words_map = (data[["source", "source_words"]]
                     .drop_duplicates("source")
                     .set_index("source")["source_words"]
                     .to_dict())

    # Per damage_id: total amount, first source, first frame
    per_cast = (data.groupby("damage_id")
                .agg(amount=("amount", "sum"), source=("source", "first"), frame=("frame", "first"))
                .reset_index())
    per_cast = per_cast[per_cast["source"].notna()]

    stats = (per_cast.groupby("source")["amount"]
             .agg(damage_ids="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)

    ordered = stats["source"].tolist()
    data_by_name = []
    ht = ("Total Damage: <b>%{y:.1f}</b><br>"
          "Cast ID: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}"
          "<extra></extra>")
    for source in ordered:
        srow = stats[stats["source"] == source].iloc[0]
        label = _spell_label(source, words_map.get(source, source), srow["mean"], srow["std"])
        rows = per_cast[per_cast["source"] == source]
        values = rows["amount"].tolist()
        cd = [[int(r["damage_id"]), int(r["frame"])] for _, r in rows.iterrows()]
        data_by_name.append((label, values, cd, ht))

    fig = _box_fig(data_by_name, "Damage Dealt per Spell (per cast total)")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats[["source", "damage_ids", "mean", "median", "std", "min", "max"]].copy()
    for col in ["mean", "median", "std", "min", "max"]:
        tbl[col] = tbl[col].round(1)
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 3c: Targets hit per spell per cast
# ---------------------------------------------------------------------------

def section_targets_per_cast(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html)."""
    data = _filter_damage(df)
    if data.empty:
        return "<p>No data.</p>", ""

    words_map: dict[str, str] = {}
    if "source_words" in data.columns:
        words_map = (data[["source", "source_words"]]
                     .drop_duplicates("source")
                     .set_index("source")["source_words"]
                     .to_dict())

    # Per damage_id: count hits, first source, first frame
    per_cast = (data.groupby("damage_id")
                .agg(targets=("amount", "count"), source=("source", "first"), frame=("frame", "first"))
                .reset_index())
    per_cast = per_cast[per_cast["source"].notna()]

    stats = (per_cast.groupby("source")["targets"]
             .agg(damage_ids="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)

    ordered = stats["source"].tolist()
    max_targets = int(per_cast["targets"].max()) if not per_cast.empty else 1

    fig = go.Figure()
    for source in ordered:
        srow = stats[stats["source"] == source].iloc[0]
        label = _spell_label(source, words_map.get(source, source), srow["mean"], srow["std"])
        values = per_cast[per_cast["source"] == source]["targets"].tolist()
        fig.add_trace(go.Histogram(
            x=values,
            name=label,
            opacity=0.75,
            histnorm="percent",
            xbins=dict(start=0.5, end=max_targets + 0.5, size=1),
        ))
    fig.update_layout(
        barmode="group",
        title=dict(text="Targets Hit per Spell (per cast)", font=dict(color="#ccc")),
        paper_bgcolor="#111",
        plot_bgcolor="#1a1a1a",
        font=dict(color="#ccc"),
        legend=dict(bgcolor="#222", bordercolor="#444", borderwidth=1),
        xaxis=dict(title="Targets hit", dtick=1, tick0=1, gridcolor="#333"),
        yaxis=dict(title="% of casts", gridcolor="#333"),
    )
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats[["source", "damage_ids", "mean", "median", "std", "min", "max"]].copy()
    for col in ["mean", "median", "std", "min", "max"]:
        tbl[col] = tbl[col].round(2)
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 4: Elemental-corrected damage per creature
# ---------------------------------------------------------------------------

def section_damage_per_creature_elem_corrected(df: pd.DataFrame) -> tuple[str, str]:
    """Per-creature damage with the creature's elemental resistance divided out.

    Reads the 'amount_elem_corrected' column produced by damage_summary.py
    (amount / base_resist). Rows without a resolvable element or resistance
    have NaN there and are dropped.
    """
    if "amount_elem_corrected" not in df.columns:
        return ("<p>No <code>amount_elem_corrected</code> column in damage.csv "
                "— re-run damage_summary.py.</p>", "")

    data = _filter_damage(df)
    data = data[data["amount_elem_corrected"].notna()].copy()
    if data.empty:
        return "<p>No data.</p>", ""

    stats = (data.groupby("creature")["amount_elem_corrected"]
             .agg(count="count", mean="mean", median="median", std="std", min="min", max="max")
             .reset_index()
             .sort_values("mean", ascending=False))
    stats["std"] = stats["std"].fillna(0)

    def _mods(r: pd.Series) -> str:
        parts = []
        if r.get("critical"):   parts.append("crit")
        if r.get("is_bounty"):  parts.append("bounty")
        if r.get("is_prey"):    parts.append("prey")
        if r.get("is_exposed"): parts.append("exposed")
        return ", ".join(parts) or "—"

    ordered = stats["creature"].tolist()
    data_by_name = []
    ht = ("Corrected: <b>%{y:.0f}</b><br>"
          "Raw: %{customdata[3]}<br>"
          "Creature: %{customdata[0]}<br>"
          "Frame: %{customdata[1]}<br>"
          "Modifiers: %{customdata[2]}"
          "<extra></extra>")
    for creature in ordered:
        srow = stats[stats["creature"] == creature].iloc[0]
        label = f"{creature}<br>({srow['mean']:.0f} ± {srow['std']:.0f})"
        rows = data[data["creature"] == creature]
        values = rows["amount_elem_corrected"].tolist()
        cd = [[creature, int(r["frame"]), _mods(r), int(r["amount"])] for _, r in rows.iterrows()]
        data_by_name.append((label, values, cd, ht))

    fig = _box_fig(data_by_name, "Elemental-Corrected Damage per Creature (amount ÷ creature resistance)")
    fig.update_yaxes(title="Elemental-corrected damage")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats.copy()
    for col in ["mean", "median", "std", "min", "max"]:
        tbl[col] = tbl[col].round(1)
    tbl = tbl.rename(columns={"count": "hits"})
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 5: Critical hit rate per creature
# ---------------------------------------------------------------------------

def section_crit_rate_per_monster(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html)."""
    # Include kill hits and unsourced hits. Include low-blow crits (modifier on
    # base hit row). Exclude separate charm proc rows (zap, freeze, etc.).
    mask = df["charms"].isna() | df["charms"].isin(_PER_CAST_CHARMS)
    data = df[mask].copy()
    if data.empty:
        return "<p>No data.</p>", ""

    per_pair = (
        data.groupby(["damage_id", "creature"])["critical"]
        .any()
        .rename("is_crit")
        .reset_index()
    )
    stats = (
        per_pair.groupby("creature")
        .agg(total=("is_crit", "count"), crits=("is_crit", "sum"))
        .reset_index()
    )
    stats["rate"] = stats["crits"] / stats["total"]
    stats = stats[stats["crits"] > 0].sort_values("rate", ascending=False)

    if stats.empty:
        return "<p>No critical hits found.</p>", ""

    ht = ("Rate: <b>%{y:.1%}</b><br>"
          "Crits: %{customdata[0]} / %{customdata[1]} cast-targets"
          "<extra></extra>")
    x_vals = stats["creature"].tolist()
    y_vals = stats["rate"].tolist()
    cd = [[int(r["crits"]), int(r["total"])] for _, r in stats.iterrows()]
    traces = [("crit rate", x_vals, y_vals, cd, ht)]

    fig = _bar_fig(traces, "Critical Hit Rate per Creature", "Crit Rate")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats[["creature", "rate", "crits", "total"]].copy()
    tbl["rate"] = tbl["rate"].map("{:.1%}".format)
    tbl = tbl.rename(columns={"rate": "crit_rate", "crits": "crit_hits", "total": "cast_targets"})
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 5: True critical hit rate per spell
# ---------------------------------------------------------------------------

def section_crit_rate_per_spell(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html).

    A 'true crit' is a cast where every hit (across all targets) was critical.
    Low blow charm-modified crits are excluded from this count: a damage_id
    where only the low-blow target critted will not be marked as a true crit.
    """
    # Sourced hits only; exclude separate charm proc rows (includes low-blow exclusion).
    mask = df["source"].notna() & df["charms"].isna()
    data = df[mask].copy()
    if data.empty:
        return "<p>No data.</p>", ""

    id_stats = (
        data.groupby("damage_id")["critical"]
        .agg(total="count", crits="sum")
        .reset_index()
    )
    id_stats["true_crit"] = id_stats["crits"] == id_stats["total"]
    data = data.merge(id_stats[["damage_id", "true_crit"]], on="damage_id")

    deduped = data.drop_duplicates(["damage_id", "source"])

    # Build source → original words map
    words_map: dict[str, str] = {}
    if "source_words" in deduped.columns:
        words_map = (deduped[["source", "source_words"]]
                     .drop_duplicates("source")
                     .set_index("source")["source_words"]
                     .to_dict())

    stats = (
        deduped.groupby("source")
        .agg(total=("true_crit", "count"), crits=("true_crit", "sum"))
        .reset_index()
    )
    stats["rate"] = stats["crits"] / stats["total"]
    stats = stats[stats["crits"] > 0].sort_values("rate", ascending=False)

    if stats.empty:
        return "<p>No true critical hits found.</p>", ""

    ht = ("Rate: <b>%{y:.1%}</b><br>"
          "True crits: %{customdata[0]} / %{customdata[1]} casts"
          "<extra></extra>")
    x_vals = [
        _spell_label(s, words_map.get(s, s), 0, 0).split("<br>")[0]
        for s in stats["source"]
    ]
    y_vals = stats["rate"].tolist()
    cd = [[int(r["crits"]), int(r["total"])] for _, r in stats.iterrows()]
    traces = [("true crit rate", x_vals, y_vals, cd, ht)]

    fig = _bar_fig(traces, "True Critical Hit Rate per Spell", "True Crit Rate")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = stats[["source", "rate", "crits", "total"]].copy()
    tbl["rate"] = tbl["rate"].map("{:.1%}".format)
    tbl = tbl.rename(columns={"rate": "true_crit_rate", "crits": "true_crits", "total": "casts"})

    def _combined_row(label: str, mask) -> dict:
        id_stats = (
            df[mask].groupby("damage_id")["critical"]
            .agg(total="count", crits="sum")
            .reset_index()
        )
        id_stats["true_crit"] = id_stats["crits"] == id_stats["total"]
        deduped = id_stats.drop_duplicates("damage_id")
        n_total = len(deduped)
        n_crits = int(deduped["true_crit"].sum())
        return {
            "source": label,
            "true_crit_rate": f"{n_crits / n_total:.1%}" if n_total else "—",
            "true_crits": n_crits,
            "casts": n_total,
        }

    base = df["charms"].isna()
    combined_rows = pd.DataFrame([
        _combined_row("All (excl. unsourced)", base & df["source"].notna()),
        _combined_row("All (incl. unsourced)", base),
    ])
    tbl = pd.concat([tbl, combined_rows], ignore_index=True)

    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Chart 6: Charm trigger rates
# ---------------------------------------------------------------------------

def section_charm_rates(df: pd.DataFrame) -> tuple[str, str]:
    """Returns (plotly_html, table_html).

    For low blow / savage blow (per-cast charms): rate = charm triggers per
    cast-target pair (deduped by damage_id × creature).
    For other charms (proc charms like zap/freeze): rate = charm proc hits /
    non-charm non-kill hits per creature.
    """
    charm_rows = df[df["charms"].notna()]
    if charm_rows.empty:
        return "<p>No charm data found.</p>", ""

    all_charms: list[str] = sorted(
        {c.strip() for s in charm_rows["charms"] for c in s.split(", ")}
    )

    results: list[dict] = []

    for charm in all_charms:
        if charm in _PER_CAST_CHARMS:
            # Include all base hit rows + this charm's modifier rows; include kills.
            mask = df["charms"].isna() | df["charms"].str.contains(charm, na=False)
            data = df[mask]
            per_pair = (
                data.groupby(["damage_id", "creature"])
                .apply(lambda g: g["charms"].str.contains(charm, na=False).any(), include_groups=False)
                .rename("has_charm")
                .reset_index()
            )
            stats = (
                per_pair.groupby("creature")
                .agg(total=("has_charm", "count"), charm_triggers=("has_charm", "sum"))
                .reset_index()
            )
            stats["rate"] = stats["charm_triggers"] / stats["total"]
            for _, row in stats[stats["charm_triggers"] > 0].iterrows():
                results.append({
                    "charm": charm, "creature": row["creature"],
                    "rate": row["rate"],
                    "total": int(row["total"]),
                    "charm_hits": int(row["charm_triggers"]),
                })
        else:
            # Denominator: non-kill, non-charm hits per creature.
            # Numerator: charm proc rows (kill hits included — proc already happened).
            for creature, grp in df.groupby("creature"):
                non_charm_hits = int(
                    (grp["charms"].isna() & ~grp["kill"].astype(bool)).sum()
                )
                charm_hits = int(grp["charms"].str.contains(charm, na=False).sum())
                if charm_hits == 0 or non_charm_hits == 0:
                    continue
                results.append({
                    "charm": charm, "creature": creature,
                    "rate": charm_hits / non_charm_hits,
                    "total": non_charm_hits,
                    "charm_hits": charm_hits,
                })

    if not results:
        return "<p>No charm trigger data found.</p>", ""

    results_df = pd.DataFrame(results)

    traces = []
    ht = ("Rate: <b>%{y:.1%}</b><br>"
          "Charm hits: %{customdata[0]} / %{customdata[1]}"
          "<extra></extra>")
    for charm in all_charms:
        subset = results_df[results_df["charm"] == charm].sort_values("rate", ascending=False)
        if subset.empty:
            continue
        x_vals = subset["creature"].tolist()
        y_vals = subset["rate"].tolist()
        cd = [[int(r["charm_hits"]), int(r["total"])] for _, r in subset.iterrows()]
        traces.append((charm, x_vals, y_vals, cd, ht))

    fig = _bar_fig(traces, "Charm Trigger Rates", "Trigger Rate")
    plot_html = fig.to_html(include_plotlyjs=False, full_html=False)

    tbl = results_df[["charm", "creature", "rate", "charm_hits", "total"]].copy()
    tbl["rate"] = tbl["rate"].map("{:.1%}".format)
    tbl = tbl.sort_values(["charm", "rate"], ascending=[True, False])
    table_html = _html_table(tbl)

    return plot_html, table_html


# ---------------------------------------------------------------------------
# Loot drop tables
# ---------------------------------------------------------------------------

def section_loot_drops(loot_df: pd.DataFrame) -> str:
    """Render one per-creature drop table. Returns the combined HTML body
    (without an outer <section> wrapper — that's added in build_report).
    """
    if loot_df is None or loot_df.empty:
        return "<p>No loot data — run loot_summary.py.</p>"

    parts: list[str] = []
    kills_per_creature = (
        loot_df.drop_duplicates("loot_id")["creature"].value_counts()
    )
    for creature, kills in kills_per_creature.items():
        rows = loot_df[loot_df["creature"] == creature]
        # Per-item aggregation. "drops" = number of loot events containing the
        # item; "drop_rate" = drops / kills (incl. nothing-only kills, since we
        # write a "nothing" row for those). avg_count is mean of counts when
        # the item dropped (excluding the count=0 'nothing' rows).
        agg = (rows.groupby("item")
                   .agg(drops=("loot_id", "nunique"),
                        avg_count=("count", "mean"),
                        total=("count", "sum"))
                   .reset_index())
        agg["drop_rate"] = agg["drops"] / kills
        agg = agg.sort_values(["drop_rate", "total"], ascending=False)
        agg["drop_rate"] = (agg["drop_rate"] * 100).round(1).astype(str) + "%"
        agg["avg_count"] = agg["avg_count"].round(2)
        tbl = agg[["item", "drops", "drop_rate", "avg_count", "total"]]
        parts.append(
            f'<div style="margin:30px 0;">'
            f'<h2>{creature} <span style="color:#888;font-weight:normal;font-size:14px;">'
            f'({kills} kills)</span></h2>'
            f'{_html_table(tbl)}'
            f'</div>'
        )
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# HTML report
# ---------------------------------------------------------------------------

def build_report(df: pd.DataFrame, video_name: str, loot_df: pd.DataFrame | None = None) -> str:
    game_times = df["game_time"].dropna()
    t_start  = game_times.iloc[0]  if not game_times.empty else "?"
    t_end    = game_times.iloc[-1] if not game_times.empty else "?"
    duration = _duration_str(t_start, t_end) if t_start != "?" else "?"

    p1_plot, p1_table = section_damage_per_creature(df)
    p2_plot, p2_table = section_damage_per_spell_all(df)
    p3_plot, p3_table = section_damage_per_spell_per_cast(df)
    p3b_plot, p3b_table = section_damage_per_spell_per_cast_total(df)
    p3c_plot, p3c_table = section_targets_per_cast(df)
    p4_plot, p4_table = section_damage_per_creature_elem_corrected(df)
    p5_plot, p5_table = section_crit_rate_per_monster(df)
    p6_plot, p6_table = section_crit_rate_per_spell(df)
    p7_plot, p7_table = section_charm_rates(df)
    loot_html         = section_loot_drops(loot_df) if loot_df is not None else None

    section_style = "margin:40px 0;"
    group_style   = "margin:60px 0 20px 0;"
    h1_group_style = "color:#fff;border-bottom:2px solid #666;padding-bottom:8px;font-size:22px;"
    h2_style = "color:#eee;border-bottom:1px solid #444;padding-bottom:6px;"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Hunt Analysis \u2014 {video_name}</title>
<style>
  body {{ background:#111;color:#ccc;font-family:sans-serif;max-width:1200px;margin:0 auto;padding:24px; }}
  h1 {{ color:#fff; }}
  h2 {{ {h2_style} }}
  p.meta {{ color:#888;margin-top:-12px; }}
</style>
</head>
<body>
<h1>Hunt Analysis \u2014 {video_name}</h1>
<p class="meta">{t_start} \u2192 {t_end} ({duration})</p>

<section style="{group_style}">
<h1 style="{h1_group_style}">Raw Damage</h1>

<div style="{section_style}">
  <h2>Damage Dealt per Creature</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Excludes kill hits, unsourced hits, and charm proc hits.</p>
  {p1_plot}
  {p1_table}
</div>

<div style="{section_style}">
  <h2>Damage Dealt per Spell (all instances)</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Excludes kill hits, unsourced hits, and charm proc hits. Each point is one individual hit.</p>
  {p2_plot}
  {p2_table}
</div>

<div style="{section_style}">
  <h2>Damage Dealt per Spell (per cast average)</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Excludes kill hits, unsourced hits, and charm proc hits. Each point is the average damage across all targets hit by one cast.</p>
  {p3_plot}
  {p3_table}
</div>

<div style="{section_style}">
  <h2>Damage Dealt per Spell (per cast total)</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Excludes kill hits, unsourced hits, and charm proc hits. Each point is the total damage across all targets hit by one cast.</p>
  {p3b_plot}
  {p3b_table}
</div>

<div style="{section_style}">
  <h2>Targets Hit per Spell (per cast)</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Excludes kill hits, unsourced hits, and charm proc hits. Each point is the number of creatures hit by one cast.</p>
  {p3c_plot}
  {p3c_table}
</div>
</section>

<section style="{group_style}">
<h1 style="{h1_group_style}">Detailed Damage Analysis</h1>

<div style="{section_style}">
  <h2>Elemental-Corrected Damage per Creature</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Same filters as &ldquo;Damage Dealt per Creature&rdquo;. Each hit is divided by the creature&rsquo;s resistance to the spell&rsquo;s element, so distributions can be compared across creatures independent of their elemental profile. Hits with unknown element or resistance are excluded.</p>
  {p4_plot}
  {p4_table}
</div>
</section>

<section style="{group_style}">
<h1 style="{h1_group_style}">Probability Analysis</h1>

<div style="{section_style}">
  <h2>Critical Hit Rate per Creature</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Includes kill hits and unsourced hits. Includes low blow charm-modified crits. Deduped by cast &times; creature \u2014 one data point per (damage_id, creature) pair. Only creatures with at least one crit are shown.</p>
  {p5_plot}
  {p5_table}
</div>

<div style="{section_style}">
  <h2>True Critical Hit Rate per Spell</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Sourced hits only. A cast counts as a true crit only if every target was critically hit. Low blow charm-modified crits are excluded, so a cast where only the low-blow target critted is not counted as a true crit. Only spells with at least one true crit are shown.</p>
  {p6_plot}
  {p6_table}
</div>

<div style="{section_style}">
  <h2>Charm Trigger Rates</h2>
  <p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">Low blow / savage blow: rate per cast&ndash;target pair (deduped by damage_id &times; creature). Other charms (zap, freeze, etc.): charm proc hits &divide; non-kill base hits per creature. Only charm/creature pairs with at least one trigger are shown.</p>
  {p7_plot}
  {p7_table}
</div>
</section>
"""

    if loot_html is not None:
        html += f"""
<section style="{group_style}">
<h1 style="{h1_group_style}">Loot</h1>
<p style="color:#888;font-style:italic;font-size:13px;margin-top:-8px;">
  One drop table per creature. <code>drops</code> = loot events containing the item.
  <code>drop_rate</code> = drops &divide; kills.
  <code>avg_count</code> = mean count when dropped (0 for &ldquo;nothing&rdquo; rows).
  <code>total</code> = sum of all drops.
</p>
{loot_html}
</section>
"""

    html += """
</body>
</html>"""
    return html


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Battle analysis charts and summary")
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
        print(f"Applied spell names from spells.json")

    loot_csv_path = output_dir / "loot.csv"
    loot_df: pd.DataFrame | None = None
    if loot_csv_path.exists():
        loot_df = pd.read_csv(loot_csv_path)
        print(f"Loaded {len(loot_df)} rows from loot.csv")
    else:
        print("No loot.csv found — Loot section will be skipped.")

    print("Building report...")
    html = build_report(df, video_name, loot_df=loot_df)
    out_path = analysis_dir / "summary.html"
    out_path.write_text(html)
    print(f"Done → {out_path}")


if __name__ == "__main__":
    main()
