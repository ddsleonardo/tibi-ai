"""
Analyse combat data from clean_log.json.

Usage:
    python analyse.py <video_path> [--output-dir output/<video>/] [--no-plots]
"""

import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # non-interactive backend
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

# ── Constants ─────────────────────────────────────────────────────────────────

DAMAGE_TYPES = {"damage_dealt", "damage_dealt_by_player"}
EXP_GAINED = "experience_gained"

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower", "thunderstorm", "sudden death",
    "energy bomb",
}

RUNE_ATTRIBUTION_FRAMES = 30

RUNE_ELEMENT = {
    "great fireball": "fire",
    "avalanche":      "ice",
    "stone shower":   "earth",
    "thunderstorm":   "energy",
    "sudden death":   "death",
    "energy bomb":    "energy",
}

# Tibia's element resistance field names in TibiaWiki API
ELEMENT_FIELD = {
    "fire":     "fireDmgMod",
    "ice":      "iceDmgMod",
    "energy":   "energyDmgMod",
    "earth":    "earthDmgMod",
    "death":    "deathDmgMod",
    "holy":     "holyDmgMod",
    "physical": "physicalDmgMod",
}

# Expose Weakness adds a flat bonus to the creature's element sensitivity
EXPOSE_WEAKNESS_BONUS = 0.04


# ── Phase 1: build damage DataFrame ───────────────────────────────────────────

def build_damage_df(entries: list[dict]) -> pd.DataFrame:
    """Build a DataFrame of all damage dealt events with attack_id grouping."""
    rows = []
    attack_id = 0
    prev_frame = None
    prev_player = None

    pending_rune: str | None = None
    pending_frame: int = 0
    rune_attributed_frame: int | None = None

    for e in entries:
        if e.get("status") == "full":
            pending_rune = None

        if e["type"] == "item_use":
            item = e.get("item", "").lower().rstrip(". '\"")
            for rune in DAMAGE_RUNES:
                if rune in item:
                    pending_rune = rune
                    pending_frame = e["frame"]
                    break

        if e["type"] not in DAMAGE_TYPES:
            if e["type"] == EXP_GAINED and rows:
                rows[-1]["kill"] = True
            continue

        player = "you" if e["type"] == "damage_dealt" else e.get("player", "unknown")
        frame = e["frame"]

        if rune_attributed_frame is not None and frame != rune_attributed_frame:
            pending_rune = None
            rune_attributed_frame = None

        source: str | None = None
        if player == "you" and pending_rune is not None:
            if 0 < frame - pending_frame <= RUNE_ATTRIBUTION_FRAMES:
                source = pending_rune
                rune_attributed_frame = frame
            else:
                pending_rune = None

        if frame != prev_frame or player != prev_player:
            attack_id += 1
            prev_frame = frame
            prev_player = player

        bonus = e.get("bonus") or ""
        bonus_l = bonus.lower()
        rows.append({
            "attack_id":  attack_id,
            "timestamp":  e["timestamp"],
            "game_time":  e["game_time"],
            "frame":      frame,
            "player":     player,
            "creature":   e["creature"],
            "amount":     e["amount"],
            "critical":   e.get("critical", False),
            "bonus":      bonus or None,
            "is_bounty":  "bounty" in bonus_l,
            "is_exposed": "expose" in bonus_l,
            "source":     source,
            "kill":       False,
        })

    return pd.DataFrame(rows)


# ── Phase 2: TibiaWiki resistances ────────────────────────────────────────────

def _parse_mod(value: str) -> float | None:
    """Parse '70%' or '100%?' into 0.70. Returns None on failure."""
    if not value:
        return None
    v = value.strip().rstrip("?%")
    try:
        return float(v) / 100.0
    except ValueError:
        return None


def fetch_creature_resistances(
    creatures: set[str],
    cache_path: Path,
) -> dict[str, dict[str, float]]:
    """Return {creature: {element: resistance_fraction}} for all requested creatures.

    Fetches missing entries from TibiaWiki and updates the cache file.
    """
    cache: dict[str, dict[str, float]] = {}
    if cache_path.exists():
        with open(cache_path) as f:
            cache = json.load(f)

    missing = {c for c in creatures if c not in cache}
    if missing:
        print(f"Fetching resistances for {len(missing)} creatures from TibiaWiki...")

    for name in sorted(missing):
        url = "https://tibiawiki.dev/api/creatures/" + urllib.parse.quote(name)
        try:
            resp = urllib.request.urlopen(url, timeout=10)
            data = json.loads(resp.read())
            resistances = {}
            for elem, field in ELEMENT_FIELD.items():
                val = data.get(field, "")
                parsed = _parse_mod(str(val))
                if parsed is not None:
                    resistances[elem] = parsed
            cache[name] = resistances
            print(f"  {name}: {resistances}")
        except Exception as exc:
            print(f"  WARNING: could not fetch '{name}': {exc}")
            cache[name] = {}

    if missing:
        with open(cache_path, "w") as f:
            json.dump(cache, f, indent=2)
        print(f"  Resistances cached to {cache_path}")

    return cache


# ── Phase 3: true damage ──────────────────────────────────────────────────────

def prompt_player_mults(players_with_runes: list[str]) -> dict[str, dict[str, float]]:
    """Interactively ask for critical and talisman multipliers per player."""
    mults = {}
    if not players_with_runes:
        return mults

    print("\nModifier multipliers for true damage calculation.")
    print("Enter 1.0 if a modifier does not apply.\n")
    for player in players_with_runes:
        print(f"Player: '{player}'")
        while True:
            try:
                crit = float(input("  Critical hit multiplier [e.g. 1.5]: ").strip() or "1.0")
                break
            except ValueError:
                print("  Please enter a number.")
        while True:
            try:
                talisman = float(input("  Bounty Talisman multiplier [e.g. 1.1]: ").strip() or "1.0")
                break
            except ValueError:
                print("  Please enter a number.")
        mults[player] = {"crit": crit, "talisman": talisman}
        print()
    return mults


def add_true_damage(
    df: pd.DataFrame,
    resistances: dict[str, dict[str, float]],
    player_mults: dict[str, dict[str, float]],
) -> pd.DataFrame:
    """Add a 'true_damage' column to df for rune hits where resistances are known."""
    true_dmg = []
    for _, row in df.iterrows():
        if not row["source"]:
            true_dmg.append(np.nan)
            continue

        element = RUNE_ELEMENT.get(row["source"])
        creature_res = resistances.get(row["creature"], {})
        base_resist = creature_res.get(element) if element else None

        if base_resist is None:
            true_dmg.append(np.nan)
            continue

        eff_resist = base_resist + (EXPOSE_WEAKNESS_BONUS if row["is_exposed"] else 0.0)
        mult = eff_resist

        pm = player_mults.get(row["player"], {"crit": 1.0, "talisman": 1.0})
        if row["critical"]:
            mult *= pm["crit"]
        if row["is_bounty"]:
            mult *= pm["talisman"]

        true_dmg.append(row["amount"] / mult if mult > 0 else np.nan)

    df = df.copy()
    df["true_damage"] = true_dmg
    return df


# ── Phase 4: plots ────────────────────────────────────────────────────────────

sns.set_theme(style="whitegrid", palette="muted")
RUNE_COLORS = {
    "great fireball": "#e05c2a",
    "avalanche":      "#5ab4d6",
    "stone shower":   "#7db87d",
    "thunderstorm":   "#a06fc8",
    "sudden death":   "#2a2a2a",
    "energy bomb":    "#b066cc",
}


def plot_rune_damage(df: pd.DataFrame, plots_dir: Path) -> None:
    """Box + strip plots of observed damage per rune × creature."""
    rune_df = df[df["source"].notna() & ~df["source"].str.contains("bomb") & ~df["kill"]].copy()
    if rune_df.empty:
        print("  No rune hits to plot.")
        return

    runes = sorted(rune_df["source"].unique())
    n = len(runes)
    fig, axes = plt.subplots(1, n, figsize=(max(6 * n, 8), 6), squeeze=False)
    fig.suptitle("Rune damage by creature", fontsize=14, y=1.01)

    for ax, rune in zip(axes[0], runes):
        sub = rune_df[rune_df["source"] == rune]
        creatures = sorted(sub["creature"].unique())
        color = RUNE_COLORS.get(rune, "#888888")

        sns.boxplot(data=sub, x="creature", y="amount", order=creatures,
                    color=color, ax=ax, fliersize=0, width=0.5)
        sns.stripplot(data=sub, x="creature", y="amount", order=creatures,
                      color="black", alpha=0.3, size=3, jitter=True, ax=ax)

        ax.set_title(rune.title(), fontsize=11)
        ax.set_xlabel("")
        ax.set_ylabel("Damage" if ax == axes[0][0] else "")
        ax.tick_params(axis="x", rotation=20)

        for i, creature in enumerate(creatures):
            csub = sub[sub["creature"] == creature]
            ax.text(i, csub["amount"].max() * 1.02,
                    f"n={len(csub)}\nμ={csub['amount'].mean():.0f}",
                    ha="center", va="bottom", fontsize=7)

    plt.tight_layout()
    path = plots_dir / "rune_damage.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_creature_healing(entries: list[dict], plots_dir: Path) -> None:
    """Box + strip plots of creature self-healing per creature."""
    rows = [{"creature": e["creature"], "amount": e["amount"]}
            for e in entries if e["type"] == "creature_heal"]
    if not rows:
        print("  No creature heal events to plot.")
        return

    hdf = pd.DataFrame(rows)
    creatures = hdf.groupby("creature")["amount"].sum().sort_values(ascending=False).index.tolist()

    fig, ax = plt.subplots(figsize=(max(6, len(creatures) * 1.5), 5))
    sns.boxplot(data=hdf, x="creature", y="amount", order=creatures,
                hue="creature", palette="muted", legend=False, ax=ax, fliersize=0, width=0.5)
    sns.stripplot(data=hdf, x="creature", y="amount", order=creatures,
                  color="black", alpha=0.3, size=3, jitter=True, ax=ax)

    ax.set_title("Creature self-healing per tick")
    ax.set_xlabel("")
    ax.set_ylabel("HP healed")
    ax.tick_params(axis="x", rotation=20)

    for i, creature in enumerate(creatures):
        csub = hdf[hdf["creature"] == creature]
        ax.text(i, csub["amount"].max() * 1.02,
                f"n={len(csub)}\nμ={csub['amount'].mean():.0f}",
                ha="center", va="bottom", fontsize=7)

    plt.tight_layout()
    path = plots_dir / "creature_healing.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_mana_drain(entries: list[dict], plots_dir: Path) -> None:
    """Box + strip plots of mana drain per creature × victim."""
    rows = []
    for e in entries:
        if e["type"] == "mana_drain":
            rows.append({"creature": e["creature"], "victim": "you", "amount": e["amount"]})
        elif e["type"] == "player_mana_drain":
            rows.append({"creature": e["creature"], "victim": e["player"], "amount": e["amount"]})

    if not rows:
        print("  No mana drain events to plot.")
        return

    mdf = pd.DataFrame(rows)
    creatures = sorted(mdf["creature"].unique())
    n = len(creatures)

    fig, axes = plt.subplots(1, n, figsize=(max(6, n * 3), 5), squeeze=False)
    fig.suptitle("Mana drained per event by creature", fontsize=13)

    for ax, creature in zip(axes[0], creatures):
        sub = mdf[mdf["creature"] == creature]
        victims = sorted(sub["victim"].unique())
        sns.boxplot(data=sub, x="victim", y="amount", order=victims,
                    hue="victim", palette="muted", legend=False, ax=ax, fliersize=0, width=0.5)
        sns.stripplot(data=sub, x="victim", y="amount", order=victims,
                      color="black", alpha=0.4, size=3, jitter=True, ax=ax)
        ax.set_title(creature, fontsize=10)
        ax.set_xlabel("")
        ax.set_ylabel("Mana drained" if ax == axes[0][0] else "")
        ax.tick_params(axis="x", rotation=15)
        for i, victim in enumerate(victims):
            vsub = sub[sub["victim"] == victim]
            ax.text(i, vsub["amount"].max() * 1.02,
                    f"n={len(vsub)}\nμ={vsub['amount'].mean():.0f}",
                    ha="center", va="bottom", fontsize=7)

    plt.tight_layout()
    path = plots_dir / "mana_drain.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_true_damage(df: pd.DataFrame, plots_dir: Path) -> None:
    """Observed vs true damage per rune × creature (one subplot per rune)."""
    rune_df = df[
        df["source"].notna() &
        ~df["source"].str.contains("bomb") &
        ~df["kill"] &
        df["true_damage"].notna()
    ].copy()
    if rune_df.empty:
        print("  No true damage data to plot.")
        return

    runes = sorted(rune_df["source"].unique())
    n = len(runes)
    fig, axes = plt.subplots(1, n, figsize=(max(8, n * 6), 6), squeeze=False)
    fig.suptitle("Observed vs true damage per rune × creature", fontsize=13, y=1.01)

    KIND_PALETTE = {"observed": "#6baed6", "true": "#fd8d3c"}

    for ax, rune in zip(axes[0], runes):
        sub = rune_df[rune_df["source"] == rune]
        creatures = sorted(sub["creature"].unique())

        # Melt to long form for this rune
        records = []
        for _, row in sub.iterrows():
            records.append({"creature": row["creature"], "kind": "observed", "damage": row["amount"]})
            records.append({"creature": row["creature"], "kind": "true",     "damage": row["true_damage"]})
        long = pd.DataFrame(records)

        sns.boxplot(data=long, x="creature", y="damage", hue="kind",
                    order=creatures, hue_order=["observed", "true"],
                    palette=KIND_PALETTE, fliersize=0, width=0.6, ax=ax)

        # Annotate medians
        n_creatures = len(creatures)
        for i, creature in enumerate(creatures):
            for j, kind in enumerate(["observed", "true"]):
                csub = long[(long["creature"] == creature) & (long["kind"] == kind)]
                med = csub["damage"].median()
                # Box positions: within each x-group, observed is left, true is right
                offset = -0.2 + j * 0.4
                ax.text(i + offset, med, f"{med:.0f}",
                        ha="center", va="bottom", fontsize=7)

        ax.set_title(rune.title(), fontsize=11)
        ax.set_xlabel("")
        ax.set_ylabel("Damage" if ax == axes[0][0] else "")
        ax.tick_params(axis="x", rotation=20)
        ax.legend(title="", fontsize=8)

    plt.tight_layout()
    path = plots_dir / "true_damage.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


# ── Skip detection ─────────────────────────────────────────────────────────────

def find_skips(entries: list[dict]) -> list[dict]:
    damage_frames = {}
    for e in entries:
        if e["type"] in DAMAGE_TYPES:
            frame = e["frame"]
            if frame not in damage_frames:
                damage_frames[frame] = {
                    "frame":     frame,
                    "timestamp": e["timestamp"],
                    "game_time": e["game_time"],
                    "status":    e.get("status", "new"),
                }

    sorted_frames = sorted(damage_frames.values(), key=lambda x: x["frame"])
    skips = []
    for i in range(1, len(sorted_frames)):
        curr = sorted_frames[i]
        prev = sorted_frames[i - 1]
        if curr["status"] == "full":
            skips.append({
                "frame":          curr["frame"],
                "timestamp":      curr["timestamp"],
                "game_time":      curr["game_time"],
                "prev_frame":     prev["frame"],
                "prev_timestamp": prev["timestamp"],
                "frame_gap":      curr["frame"] - prev["frame"],
            })
    return skips


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Analyse combat data")
    parser.add_argument("video", help="Path to the video file (used to derive output dir)")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--no-plots", action="store_true", help="Skip plot generation")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name

    with open(output_dir / "clean_log.json") as f:
        entries = json.load(f)

    # ── Damage DataFrame ──
    df = build_damage_df(entries)
    if df.empty:
        print("No damage entries found.")
        return

    kills = df[df["kill"]]["creature"].value_counts()
    total_kills = kills.sum()
    print(f"Damage log: {len(df)} hits, {df['attack_id'].nunique()} attacks, {total_kills} kills\n")
    print("Creatures killed:")
    for creature, count in kills.items():
        print(f"  {creature}: {count}")
    print()

    for player, pdf in df.groupby("player"):
        total = pdf["amount"].sum()
        crits = pdf["critical"].sum()
        attacks = pdf["attack_id"].nunique()
        avg_targets = pdf.groupby("attack_id")["creature"].count().mean()
        print(f"--- {player} ---")
        print(f"  Total damage   : {total:,}")
        print(f"  Hits: {len(pdf)} | Attacks: {attacks} | Avg targets/attack: {avg_targets:.1f}")
        print(f"  Criticals      : {int(crits)} ({crits/len(pdf)*100:.1f}%)")
        print(f"  Avg hit: {pdf['amount'].mean():,.0f} | Max hit: {pdf['amount'].max():,}")
        rune_hits = pdf["source"].notna().sum()
        if rune_hits:
            print(f"  Rune hits      : {rune_hits}")
        print()

    # ── Resistances + true damage ──
    rune_df = df[df["source"].notna() & ~df["source"].str.contains("bomb") & ~df["kill"]]
    if not rune_df.empty:
        creatures_in_rune = set(rune_df["creature"].unique())
        cache_path = output_dir / "creature_resistances.json"
        resistances = fetch_creature_resistances(creatures_in_rune, cache_path)

        players_with_runes = sorted(rune_df["player"].unique())
        player_mults = prompt_player_mults(players_with_runes)
        df = add_true_damage(df, resistances, player_mults)

        true_count = df["true_damage"].notna().sum()
        print(f"True damage computed for {true_count} rune hits.\n")
    else:
        df["true_damage"] = np.nan

    damage_path = output_dir / "damage.csv"
    df.to_csv(damage_path, index=False)
    print(f"Saved to {damage_path}\n")

    # ── Skips ──
    skips = find_skips(entries)
    skips_path = output_dir / "skips.json"
    with open(skips_path, "w") as f:
        json.dump(skips, f, indent=2)
    print(f"Potential skips: {len(skips)} (saved to {skips_path})")

    # ── Plots ──
    if not args.no_plots:
        plots_dir = output_dir / "plots"
        plots_dir.mkdir(exist_ok=True)
        print(f"\nGenerating plots → {plots_dir}/")
        plot_rune_damage(df, plots_dir)
        plot_creature_healing(entries, plots_dir)
        plot_mana_drain(entries, plots_dir)
        if "true_damage" in df.columns:
            plot_true_damage(df, plots_dir)


if __name__ == "__main__":
    main()
