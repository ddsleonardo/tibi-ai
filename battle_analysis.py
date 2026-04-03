"""
Generate battle analysis charts and a summary report from damage.csv + battle_log.json.

Usage:
    python battle_analysis.py <video_path> [--output-dir output/<video>/]

Writes to output/<video>/battle_analysis/:
    01_damage_per_creature.png
    02_damage_per_source.png
    03_true_damage_per_source.png
    04_crit_rate_per_source.png
    05_crit_rate_per_creature.png
    06_creature_healing.png
    07_mana_drain.png
    summary.md
"""

import argparse
import json
import textwrap
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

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
    """Replace spell words in the source column with their proper spell names.

    Rune names and NaN are left unchanged.
    """
    if not spell_name_map:
        return df
    df = df.copy()
    def _map(s):
        if not isinstance(s, str):
            return s
        if s in spell_name_map:
            return spell_name_map[s]
        # Runes: title-case (e.g. "thunderstorm" → "Thunderstorm")
        if s.lower() in DAMAGE_RUNES:
            return s.title()
        return s

    df["source"] = df["source"].apply(_map)
    return df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fig_and_ax(n_cats: int, height: int = 6):
    width = max(8, n_cats * 1.0)
    fig, ax = plt.subplots(figsize=(width, height))
    return fig, ax


def _save(fig, path: Path, dpi: int = 150):
    fig.tight_layout()
    fig.savefig(path, dpi=dpi)
    plt.close(fig)
    print(f"  Saved {path.name}")


def _md_table(df: pd.DataFrame) -> str:
    """Convert a DataFrame to a markdown table string."""
    header = "| " + " | ".join(str(c) for c in df.columns) + " |"
    sep    = "| " + " | ".join("---" for _ in df.columns) + " |"
    rows   = []
    for _, row in df.iterrows():
        rows.append("| " + " | ".join(str(v) for v in row) + " |")
    return "\n".join([header, sep] + rows)


def _placeholder_png(path: Path, message: str):
    fig, ax = plt.subplots(figsize=(6, 3))
    ax.text(0.5, 0.5, message, ha="center", va="center",
            fontsize=14, transform=ax.transAxes, color="grey")
    ax.axis("off")
    _save(fig, path)


# ---------------------------------------------------------------------------
# Chart 1: Damage per creature (boxplot + strip)
# ---------------------------------------------------------------------------

def chart_damage_per_creature(df: pd.DataFrame, out: Path):
    data = df[df["source"].notna() & ~df["kill"]].copy()
    if data.empty:
        _placeholder_png(out, "No sourced damage data")
        return

    order = (data.groupby("creature")["amount"]
             .median().sort_values(ascending=False).index.tolist())

    fig, ax = _fig_and_ax(len(order))
    sns.boxplot(data=data, x="creature", y="amount", order=order,
                whis=(5, 95), color="steelblue", fliersize=0, ax=ax)

    # Dots: critical=red, non-critical=grey
    for crit, color in [(False, "grey"), (True, "red")]:
        sub = data[data["critical"] == crit]
        xs = [order.index(c) for c in sub["creature"]]
        ax.scatter(xs, sub["amount"].values, color=color, alpha=0.35,
                   s=10, zorder=3, label="Critical" if crit else "Non-critical")

    ax.set_title("Damage per Creature (sourced hits, no kill hits)")
    ax.set_xlabel("")
    ax.set_ylabel("Damage")
    ax.tick_params(axis="x", rotation=45)
    ax.legend(loc="upper right", markerscale=2)
    _save(fig, out)


# ---------------------------------------------------------------------------
# Chart 2: Damage per source (boxplot, per-damage_id mean)
# ---------------------------------------------------------------------------

def chart_damage_per_source(df: pd.DataFrame, out: Path):
    data = df[df["source"].notna() & ~df["kill"]].copy()
    if data.empty:
        _placeholder_png(out, "No sourced damage data")
        return

    per_id = (data.groupby("damage_id")
              .agg(amount=("amount", "mean"), source=("source", "first"))
              .reset_index())
    per_id = per_id[per_id["source"].notna()]

    order = (per_id.groupby("source")["amount"]
             .median().sort_values(ascending=False).index.tolist())

    fig, ax = _fig_and_ax(len(order))
    sns.boxplot(data=per_id, x="source", y="amount", order=order,
                whis=(5, 95), color="steelblue", fliersize=0, ax=ax)
    sns.stripplot(data=per_id, x="source", y="amount", order=order,
                  color="navy", alpha=0.25, size=4, jitter=True, ax=ax)

    ax.set_title("Damage per Source (mean per damage_id, no kill hits)")
    ax.set_xlabel("")
    ax.set_ylabel("Mean damage per attack")
    ax.tick_params(axis="x", rotation=45)
    _save(fig, out)


# ---------------------------------------------------------------------------
# Chart 3: True damage per source (boxplot, per-damage_id mean)
# ---------------------------------------------------------------------------

def chart_true_damage_per_source(df: pd.DataFrame, out: Path):
    data = df[df["source"].notna() & ~df["kill"] & df["true_damage"].notna()].copy()
    if data.empty:
        _placeholder_png(out, "No true damage data available")
        return

    per_id = (data.groupby("damage_id")
              .agg(true_damage=("true_damage", "mean"), source=("source", "first"))
              .reset_index())
    per_id = per_id[per_id["source"].notna() & per_id["true_damage"].notna()]

    if per_id.empty:
        _placeholder_png(out, "No true damage data available")
        return

    order = (per_id.groupby("source")["true_damage"]
             .median().sort_values(ascending=False).index.tolist())

    fig, ax = _fig_and_ax(len(order))
    sns.boxplot(data=per_id, x="source", y="true_damage", order=order,
                whis=(5, 95), color="darkorange", fliersize=0, ax=ax)
    sns.stripplot(data=per_id, x="source", y="true_damage", order=order,
                  color="saddlebrown", alpha=0.25, size=4, jitter=True, ax=ax)

    ax.set_title("True Damage per Source (mean per damage_id, no kill hits)")
    ax.set_xlabel("")
    ax.set_ylabel("Mean true damage per attack")
    ax.tick_params(axis="x", rotation=45)
    _save(fig, out)


# ---------------------------------------------------------------------------
# Chart 4: Critical rate per source (horizontal bar)
# ---------------------------------------------------------------------------

def _source_category(source: str) -> str:
    if source == "(auto-attack)":
        return "(auto-attack)"
    if source.lower() in DAMAGE_RUNES:
        return "runes"
    return "spells"


def _crit_stats_per_source(df: pd.DataFrame) -> pd.DataFrame:
    """Return per-damage_id crit stats with source filled as (auto-attack)."""
    data = df[~df["kill"]].copy()
    data["source"] = data["source"].fillna("(auto-attack)")
    per_id = (data.groupby(["damage_id", "source"])
              .agg(crit=("critical", "any"))
              .reset_index())
    stats = (per_id.groupby("source")
             .agg(attacks=("crit", "count"), crits=("crit", "sum"))
             .reset_index())
    stats["crit_rate"] = stats["crits"] / stats["attacks"] * 100
    return stats


def _draw_crit_bars(ax, stats: pd.DataFrame, title: str, vertical: bool = False):
    stats = stats.sort_values("crit_rate", ascending=not vertical).copy()
    stats["label"] = stats.apply(
        lambda r: f"{r['source']} ({int(r['attacks'])})", axis=1)
    if vertical:
        ax.bar(stats["label"], stats["crit_rate"], color="tomato")
        y_max = stats["crit_rate"].max()
        for _, row in stats.iterrows():
            ax.text(row["label"], row["crit_rate"] + y_max * 0.01,
                    f'{row["crit_rate"]:.1f}%', ha="center", va="bottom", fontsize=8)
        ax.set_xticks(range(len(stats)))
        ax.set_xticklabels(stats["label"], rotation=35, ha="right")
        ax.set_ylabel("Critical rate (%)")
        ax.set_xlabel("")
    else:
        ax.barh(stats["label"], stats["crit_rate"], color="tomato")
        x_max = stats["crit_rate"].max()
        for _, row in stats.iterrows():
            ax.text(row["crit_rate"] + x_max * 0.01, row["label"],
                    f'{row["crit_rate"]:.1f}%', va="center", fontsize=8)
        ax.set_xlabel("Critical rate (%)")
        ax.set_ylabel("")
    ax.set_title(title)


def chart_crit_rate_per_source(df: pd.DataFrame, out: Path):
    if df[~df["kill"]].empty:
        _placeholder_png(out, "No damage data")
        return

    stats = _crit_stats_per_source(df)

    # Left panel: grouped (auto-attack / runes / spells)
    stats["category"] = stats["source"].apply(_source_category)
    grouped = (stats.groupby("category")
               .agg(attacks=("attacks", "sum"), crits=("crits", "sum"))
               .reset_index()
               .rename(columns={"category": "source"}))
    grouped["crit_rate"] = grouped["crits"] / grouped["attacks"] * 100

    n_right = len(stats)
    fig, (ax_l, ax_r) = plt.subplots(
        1, 2,
        figsize=(max(12, n_right * 0.9 + 4), max(4, n_right * 0.5)),
        gridspec_kw={"width_ratios": [1, max(1, n_right // 3)]},
    )

    _draw_crit_bars(ax_l, grouped, "By category", vertical=True)
    _draw_crit_bars(ax_r, stats,   "By source",   vertical=True)

    fig.suptitle("Critical Rate per Source (per damage_id)", fontsize=12)
    _save(fig, out)


# ---------------------------------------------------------------------------
# Chart 5: Critical rate per creature (horizontal bar, per damage_id)
# ---------------------------------------------------------------------------

def chart_crit_rate_per_creature(df: pd.DataFrame, out: Path):
    data = df[df["source"].notna() & ~df["kill"]].copy()
    if data.empty:
        _placeholder_png(out, "No sourced damage data")
        return

    # Per damage_id: mark crit if any hit in that id was critical
    per_id = (data.groupby(["damage_id", "creature"])
              .agg(crit=("critical", "any"))
              .reset_index())

    stats = (per_id.groupby("creature")
             .agg(damage_ids=("crit", "count"), crit_ids=("crit", "sum"))
             .reset_index())
    stats["crit_rate"] = stats["crit_ids"] / stats["damage_ids"] * 100
    stats = stats.sort_values("crit_rate", ascending=False).copy()
    stats["label"] = stats.apply(
        lambda r: f"{r['creature']} ({int(r['damage_ids'])})", axis=1)

    fig, ax = _fig_and_ax(len(stats))
    ax.bar(stats["label"], stats["crit_rate"], color="salmon")
    y_max = stats["crit_rate"].max()
    for _, row in stats.iterrows():
        ax.text(row["label"], row["crit_rate"] + y_max * 0.01,
                f'{row["crit_rate"]:.1f}%', ha="center", va="bottom", fontsize=8)
    ax.set_xticks(range(len(stats)))
    ax.set_xticklabels(stats["label"], rotation=35, ha="right")

    ax.set_title("Critical Rate per Creature (sourced attacks, no kill hits)")
    ax.set_ylabel("Critical rate (%)")
    ax.set_xlabel("")
    _save(fig, out)


# ---------------------------------------------------------------------------
# Chart 6: Creature healing (boxplot)
# ---------------------------------------------------------------------------

def chart_creature_healing(heal_entries: list[dict], out: Path):
    if not heal_entries:
        _placeholder_png(out, "No creature healing data")
        return

    data = pd.DataFrame([{"creature": e["creature"], "amount": e["amount"]}
                         for e in heal_entries])
    order = (data.groupby("creature")["amount"]
             .median().sort_values(ascending=False).index.tolist())

    fig, ax = _fig_and_ax(len(order))
    sns.boxplot(data=data, x="creature", y="amount", order=order,
                whis=(5, 95), color="mediumseagreen", fliersize=0, ax=ax)
    sns.stripplot(data=data, x="creature", y="amount", order=order,
                  color="darkgreen", alpha=0.35, size=5, jitter=True, ax=ax)

    ax.set_title("Creature Healing per Creature")
    ax.set_xlabel("")
    ax.set_ylabel("Heal amount")
    ax.tick_params(axis="x", rotation=45)
    _save(fig, out)


# ---------------------------------------------------------------------------
# Chart 7: Mana drain (boxplot)
# ---------------------------------------------------------------------------

def chart_mana_drain(drain_entries: list[dict], out: Path):
    if not drain_entries:
        _placeholder_png(out, "No mana drain data")
        return

    data = pd.DataFrame([{"creature": e["creature"], "amount": e["amount"]}
                         for e in drain_entries])
    order = (data.groupby("creature")["amount"]
             .median().sort_values(ascending=False).index.tolist())

    fig, ax = _fig_and_ax(len(order))
    sns.boxplot(data=data, x="creature", y="amount", order=order,
                whis=(5, 95), color="mediumpurple", fliersize=0, ax=ax)
    sns.stripplot(data=data, x="creature", y="amount", order=order,
                  color="indigo", alpha=0.35, size=5, jitter=True, ax=ax)

    ax.set_title("Mana Drain per Creature")
    ax.set_xlabel("")
    ax.set_ylabel("Mana drained")
    ax.tick_params(axis="x", rotation=45)
    _save(fig, out)


# ---------------------------------------------------------------------------
# Summary markdown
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
        delta += 86400  # midnight wrap
    h, rem = divmod(delta, 3600)
    m, s   = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    return f"{m}m {s}s"


def build_summary_md(
    df: pd.DataFrame,
    heal_entries: list[dict],
    drain_entries: list[dict],
    mods: dict,
    video_name: str,
) -> str:
    sourced = df[df["source"].notna() & ~df["kill"]]

    # Hunt overview
    game_times = df["game_time"].dropna()
    t_start = game_times.iloc[0] if not game_times.empty else "?"
    t_end   = game_times.iloc[-1] if not game_times.empty else "?"
    duration = _duration_str(t_start, t_end) if t_start != "?" else "?"

    total_hits = len(sourced)
    total_ids  = sourced["damage_id"].nunique()

    lines = [
        f"# Hunt Analysis — {video_name}",
        f"*{t_start} → {t_end} ({duration})*",
        "",
        f"**{total_hits} sourced hits** across **{total_ids} attacks** (kill hits excluded throughout)",
        "",
    ]

    # --- Section 1: Damage per creature ---
    lines += [
        "## Damage per Creature",
        "",
        "![Damage per creature](01_damage_per_creature.png)",
        "",
    ]

    # --- Section 2: Damage per source ---
    lines += [
        "## Damage per Source",
        "",
        "![Damage per source](02_damage_per_source.png)",
        "",
    ]

    if not sourced.empty:
        per_id = (sourced.groupby("damage_id")
                  .agg(amount=("amount", "mean"), source=("source", "first"))
                  .reset_index())
        per_id = per_id[per_id["source"].notna()]
        src_stats = (per_id.groupby("source")["amount"]
                     .agg(["count", "mean", "median", "min", "max", "std"])
                     .reset_index())
        src_stats.columns = ["source", "damage_ids", "mean", "median", "min", "max", "std"]
        for col in ["mean", "median", "min", "max", "std"]:
            src_stats[col] = src_stats[col].round(1)
        src_stats = src_stats.sort_values("median", ascending=False)
        lines += ["### Stats (per damage_id mean amount)", "", _md_table(src_stats), ""]

    # --- Section 3: True damage per source ---
    lines += [
        "## True Damage per Source",
        "",
        "![True damage per source](03_true_damage_per_source.png)",
        "",
    ]

    td_data = df[df["source"].notna() & ~df["kill"] & df["true_damage"].notna()]
    if not td_data.empty:
        td_per_id = (td_data.groupby("damage_id")
                    .agg(true_damage=("true_damage", "mean"), source=("source", "first"))
                    .reset_index())
        td_per_id = td_per_id[td_per_id["source"].notna() & td_per_id["true_damage"].notna()]
        if not td_per_id.empty:
            td_stats = (td_per_id.groupby("source")["true_damage"]
                        .agg(["count", "mean", "median", "min", "max", "std"])
                        .reset_index())
            td_stats.columns = ["source", "damage_ids", "mean", "median", "min", "max", "std"]
            for col in ["mean", "median", "min", "max", "std"]:
                td_stats[col] = td_stats[col].round(1)
            td_stats = td_stats.sort_values("median", ascending=False)
            lines += ["### Stats (per damage_id mean true damage)", "", _md_table(td_stats), ""]

    # --- Section 4: Crit rate per source ---
    lines += [
        "## Critical Rate per Source",
        "",
        "![Crit rate per source](04_crit_rate_per_source.png)",
        "",
    ]

    if not df.empty:
        crit_src = _crit_stats_per_source(df)

        # Grouped table
        crit_src["category"] = crit_src["source"].apply(_source_category)
        grouped = (crit_src.groupby("category")
                   .agg(attacks=("attacks", "sum"), crits=("crits", "sum"))
                   .reset_index()
                   .rename(columns={"category": "source"}))
        grouped["crit_rate"] = (grouped["crits"] / grouped["attacks"] * 100).round(1)
        grouped = grouped.sort_values("crit_rate", ascending=False)

        crit_src["crit_rate"] = crit_src["crit_rate"].round(1)
        crit_src = crit_src.sort_values("crit_rate", ascending=False)

        lines += ["### By category", "", _md_table(grouped), ""]
        lines += ["### By source", "", _md_table(crit_src[["source", "attacks", "crits", "crit_rate"]]), ""]

        if mods and mods.get("crit_chance"):
            ref = round((mods["crit_chance"] - 1) * 100, 1)
            lines += [f"> Crit chance modifier (from modifiers.json): +{ref}% over base", ""]

    # --- Section 5: Crit rate per creature ---
    lines += [
        "## Critical Rate per Creature",
        "",
        "![Crit rate per creature](05_crit_rate_per_creature.png)",
        "",
    ]

    if not sourced.empty:
        per_id_c = (sourced.groupby(["damage_id", "creature"])
                    .agg(crit=("critical", "any"))
                    .reset_index())
        crit_cre = (per_id_c.groupby("creature")
                    .agg(damage_ids=("crit", "count"), crit_ids=("crit", "sum"))
                    .reset_index())
        crit_cre["crit_rate"] = (crit_cre["crit_ids"] / crit_cre["damage_ids"] * 100).round(1)
        crit_cre = crit_cre.sort_values("crit_rate", ascending=False)
        lines += [_md_table(crit_cre), ""]

    # --- Section 6: Creature healing ---
    lines += [
        "## Creature Healing",
        "",
        "![Creature healing](06_creature_healing.png)",
        "",
    ]

    if heal_entries:
        heal_df = pd.DataFrame([{"creature": e["creature"], "amount": e["amount"]}
                                 for e in heal_entries])
        heal_stats = (heal_df.groupby("creature")["amount"]
                      .agg(["count", "sum", "mean", "median", "min", "max"])
                      .reset_index())
        heal_stats.columns = ["creature", "events", "total", "mean", "median", "min", "max"]
        for col in ["mean", "median"]:
            heal_stats[col] = heal_stats[col].round(1)
        heal_stats = heal_stats.sort_values("total", ascending=False)
        lines += [_md_table(heal_stats), ""]

    # --- Section 7: Mana drain ---
    lines += [
        "## Mana Drain",
        "",
        "![Mana drain](07_mana_drain.png)",
        "",
    ]

    if drain_entries:
        drain_df = pd.DataFrame([{"creature": e["creature"], "amount": e["amount"]}
                                  for e in drain_entries])
        drain_stats = (drain_df.groupby("creature")["amount"]
                       .agg(["count", "sum", "mean", "median", "min", "max"])
                       .reset_index())
        drain_stats.columns = ["creature", "events", "total", "mean", "median", "min", "max"]
        for col in ["mean", "median"]:
            drain_stats[col] = drain_stats[col].round(1)
        drain_stats = drain_stats.sort_values("total", ascending=False)
        lines += [_md_table(drain_stats), ""]

    # --- Section 8: Creature summary ---
    lines += ["## Creature Summary", ""]

    if not sourced.empty:
        # Healing totals per creature
        heal_totals: dict[str, int] = {}
        for e in heal_entries:
            heal_totals[e["creature"]] = heal_totals.get(e["creature"], 0) + e["amount"]

        per_id_s = (sourced.groupby(["damage_id", "creature"])
                    .agg(crit=("critical", "any"))
                    .reset_index())
        cre_sum = (per_id_s.groupby("creature")
                   .agg(damage_ids=("crit", "count"), crit_ids=("crit", "sum"))
                   .reset_index())

        hit_stats = (sourced.groupby("creature")
                     .agg(hits=("amount", "count"), mean_dmg=("amount", "mean"))
                     .reset_index())
        hit_stats["mean_dmg"] = hit_stats["mean_dmg"].round(1)

        summary_df = cre_sum.merge(hit_stats, on="creature")
        summary_df["crit_rate"] = (summary_df["crit_ids"] / summary_df["damage_ids"] * 100).round(1)
        summary_df["total_healing"] = summary_df["creature"].map(heal_totals).fillna(0).astype(int)
        summary_df = summary_df[["creature", "hits", "damage_ids", "mean_dmg", "crit_rate", "total_healing"]]
        summary_df = summary_df.sort_values("hits", ascending=False)
        lines += [_md_table(summary_df), ""]

    return "\n".join(lines)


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

    # Load damage.csv
    csv_path = output_dir / "damage.csv"
    if not csv_path.exists():
        print(f"ERROR: {csv_path} not found. Run damage_summary.py first.")
        return
    df = pd.read_csv(csv_path)
    print(f"Loaded {len(df)} rows from damage.csv")

    # Map spell words → proper names; title-case rune names
    spells_path = Path(__file__).parent / "spells.json"
    spell_name_map = _load_spell_name_map(spells_path)
    df = _apply_spell_names(df, spell_name_map)
    if spell_name_map:
        print(f"Applied spell names from spells.json")

    # Load battle_log.json
    log_path = output_dir / "battle_log.json"
    heal_entries, drain_entries = [], []
    if log_path.exists():
        with open(log_path) as f:
            battle_log = json.load(f)
        heal_entries  = [e for e in battle_log if e.get("type") == "creature_heal"]
        drain_entries = [e for e in battle_log if e.get("type") == "mana_drain"]
        print(f"Loaded battle_log: {len(heal_entries)} creature heals, {len(drain_entries)} mana drains")

    # Load modifiers (optional)
    mods: dict = {}
    mods_path = output_dir / "modifiers.json"
    if mods_path.exists():
        with open(mods_path) as f:
            mods = json.load(f)

    print("\nGenerating charts...")
    chart_damage_per_creature(df, analysis_dir / "01_damage_per_creature.png")
    chart_damage_per_source(df, analysis_dir / "02_damage_per_source.png")
    chart_true_damage_per_source(df, analysis_dir / "03_true_damage_per_source.png")
    chart_crit_rate_per_source(df, analysis_dir / "04_crit_rate_per_source.png")
    chart_crit_rate_per_creature(df, analysis_dir / "05_crit_rate_per_creature.png")
    chart_creature_healing(heal_entries, analysis_dir / "06_creature_healing.png")
    chart_mana_drain(drain_entries, analysis_dir / "07_mana_drain.png")

    print("\nBuilding summary.md...")
    md = build_summary_md(df, heal_entries, drain_entries, mods, video_name)
    md_path = analysis_dir / "summary.md"
    md_path.write_text(md)
    print(f"  Saved summary.md")

    print(f"\nDone → {analysis_dir}/")


if __name__ == "__main__":
    main()
