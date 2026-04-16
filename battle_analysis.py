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
# HTML report
# ---------------------------------------------------------------------------

def build_report(df: pd.DataFrame, video_name: str) -> str:
    game_times = df["game_time"].dropna()
    t_start  = game_times.iloc[0]  if not game_times.empty else "?"
    t_end    = game_times.iloc[-1] if not game_times.empty else "?"
    duration = _duration_str(t_start, t_end) if t_start != "?" else "?"

    p1_plot, p1_table = section_damage_per_creature(df)
    p2_plot, p2_table = section_damage_per_spell_all(df)
    p3_plot, p3_table = section_damage_per_spell_per_cast(df)

    section_style = "margin:40px 0;"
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

    print("Building report...")
    html = build_report(df, video_name)
    out_path = analysis_dir / "summary.html"
    out_path.write_text(html)
    print(f"Done → {out_path}")


if __name__ == "__main__":
    main()
