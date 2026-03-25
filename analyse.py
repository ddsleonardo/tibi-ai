"""
Analyse combat data from clean_log.json.

Usage:
    python analyse.py <video_path> [--output-dir output/<video>/] [--no-plots]
"""

import argparse
import json
import re
import urllib.parse
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import matplotlib
matplotlib.use("Agg")  # non-interactive backend
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

from detect_spells import detect_spell_cast, load_spell_glyphs, DAMAGE_SPELLS

# ── Constants ─────────────────────────────────────────────────────────────────

DAMAGE_TYPES = {"damage_dealt", "damage_dealt_by_player"}
EXP_GAINED = "experience_gained"

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower", "thunderstorm", "sudden death",
    "energy bomb",
}

RUNE_ATTRIBUTION_FRAMES = 9
GLOBAL_SPELL_COOLDOWN_SECONDS = 1.9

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

_CHARM_RE = re.compile(r'(\w[\w ]*charm)', re.IGNORECASE)

# Charms that roll once per attack (not per hit): the whole attack either procs or not.
# For these, proc rate = charm_attacks / eligible_attacks_on_creature.
PER_ATTACK_CHARMS = {"low blow charm", "savage blow charm"}


def _proc_charm_mask(df: pd.DataFrame) -> pd.Series:
    """True for rows that are flat-damage charm proc hits (e.g. overflux).
    These should be excluded from rune/true-damage analysis."""
    return df["bonus"].fillna("").apply(
        lambda b: any(c.lower() not in PER_ATTACK_CHARMS for c in _CHARM_RE.findall(b))
    )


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
            matched_rune = None
            for rune in DAMAGE_RUNES:
                if rune in item:
                    matched_rune = rune
                    break
            if matched_rune:
                pending_rune = matched_rune
                pending_frame = e["frame"]
            else:
                # Non-rune item use (e.g. mana potion) — rune cast failed or completed
                pending_rune = None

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

    df = pd.DataFrame(rows)
    # Drop DoT ticks and other negligible hits (≤10 damage) — these are a
    # damage-over-time component unrelated to active combat hits.
    df = df[df["amount"] > 30].reset_index(drop=True)
    return df


def _normalise_players(df: pd.DataFrame, min_hits: int = 500) -> pd.DataFrame:
    """Merge OCR variants of the same player name and drop low-hit players.

    Uses fuzzy similarity (threshold 0.75) to group names. The canonical name
    is the most frequent variant in each group. Players whose group has fewer
    than min_hits total hits are mapped to None.
    """
    counts = df["player"].value_counts()
    names = list(counts.index)

    # Build groups: canonical -> [members]
    groups: dict[str, list[str]] = {}
    mapping: dict[str, str] = {}
    for name in names:  # names sorted by frequency (most common first)
        best, best_score = None, 0.0
        for canonical in groups:
            score = SequenceMatcher(None, name, canonical).ratio()
            if score > best_score:
                best_score = score
                best = canonical
        if best and best_score >= 0.75:
            groups[best].append(name)
            mapping[name] = best
        else:
            groups[name] = [name]
            mapping[name] = name

    # Drop groups below min_hits threshold (always keep "you")
    for canonical, members in groups.items():
        if canonical == "you":
            continue
        total = sum(counts.get(m, 0) for m in members)
        if total < min_hits:
            for m in members:
                mapping[m] = None  # type: ignore[assignment]

    out = df.copy()
    out["player"] = out["player"].map(mapping)
    return out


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

def prompt_player_mults(players_with_runes: list[str]) -> dict[str, dict]:
    """Interactively ask for critical and talisman multipliers per player.

    Supports per-rune crit overrides. Structure returned:
        {player: {"crit_default": float, "crit_rune": {rune: float}, "talisman": float}}
    """
    mults = {}
    if not players_with_runes:
        return mults

    rune_names = sorted(DAMAGE_RUNES - {"energy bomb"})

    print("\nModifier multipliers for true damage calculation.")
    print("Enter 1.0 if a modifier does not apply.\n")
    for player in players_with_runes:
        print(f"Player: '{player}'")
        while True:
            try:
                crit_default = float(input("  Default critical hit multiplier [e.g. 1.5]: ").strip() or "1.0")
                break
            except ValueError:
                print("  Please enter a number.")

        # Per-rune overrides
        crit_rune = {}
        print(f"  Rune-specific crit overrides (Enter to skip each):")
        for rune in rune_names:
            raw = input(f"    {rune} [default {crit_default}]: ").strip()
            if raw:
                try:
                    crit_rune[rune] = float(raw)
                except ValueError:
                    pass

        while True:
            try:
                talisman = float(input("  Bounty Talisman multiplier [e.g. 1.1]: ").strip() or "1.0")
                break
            except ValueError:
                print("  Please enter a number.")

        mults[player] = {"crit_default": crit_default, "crit_rune": crit_rune, "talisman": talisman}
        if crit_rune:
            print(f"  Rune overrides: {crit_rune}")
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

        pm = player_mults.get(row["player"], {"crit_default": 1.0, "crit_rune": {}, "talisman": 1.0})
        if row["critical"]:
            crit_mult = pm.get("crit_rune", {}).get(row["source"]) or pm.get("crit_default", pm.get("crit", 1.0))
            mult *= crit_mult
        if row["is_bounty"]:
            mult *= pm.get("talisman", 1.0)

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
    """Box plot of all rune damage per creature; critical hits shown as points."""
    rune_df = df[df["source"].notna() & ~df["source"].str.contains("bomb", na=False) & ~df["kill"] & ~_proc_charm_mask(df)].copy()
    if rune_df.empty:
        print("  No rune hits to plot.")
        return

    runes = sorted(rune_df["source"].unique())
    n = len(runes)
    fig, axes = plt.subplots(1, n, figsize=(max(6 * n, 8), 6), squeeze=False)
    fig.suptitle("Rune damage by creature (critical hits as points)", fontsize=14, y=1.01)

    for ax, rune in zip(axes[0], runes):
        sub = rune_df[rune_df["source"] == rune]
        crit_sub = sub[sub["critical"]]
        creatures = sorted(sub["creature"].unique())
        color = RUNE_COLORS.get(rune, "#888888")

        sns.boxplot(data=sub, x="creature", y="amount", order=creatures,
                    color=color, ax=ax, fliersize=0, width=0.5)
        sns.stripplot(data=crit_sub, x="creature", y="amount", order=creatures,
                      color="black", alpha=0.4, size=3, jitter=True, ax=ax)

        ax.set_title(rune.title(), fontsize=11)
        ax.set_xlabel("")
        ax.set_ylabel("Damage" if ax == axes[0][0] else "")
        tick_labels = [f"{c}\nn={len(sub[sub['creature']==c])}, μ={sub[sub['creature']==c]['amount'].mean():.0f}"
                       for c in creatures]
        ax.set_xticks(range(len(creatures)))
        ax.set_xticklabels(tick_labels, fontsize=8)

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
    tick_labels = [f"{c}\nn={len(hdf[hdf['creature']==c])}, μ={hdf[hdf['creature']==c]['amount'].mean():.0f}"
                   for c in creatures]
    ax.set_xticks(range(len(creatures)))
    ax.set_xticklabels(tick_labels, fontsize=8)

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
        tick_labels = [f"{v}\nn={len(sub[sub['victim']==v])}, μ={sub[sub['victim']==v]['amount'].mean():.0f}"
                       for v in victims]
        ax.set_xticks(range(len(victims)))
        ax.set_xticklabels(tick_labels, fontsize=8)

    plt.tight_layout()
    path = plots_dir / "mana_drain.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_true_damage(df: pd.DataFrame, plots_dir: Path) -> None:
    """Observed vs true damage per rune × creature (one subplot per rune)."""
    rune_df = df[
        df["source"].notna() &
        ~df["source"].str.contains("bomb", na=False) &
        ~df["kill"] &
        ~_proc_charm_mask(df) &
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

        # Split violin: observed = left half, true = right half
        sns.violinplot(data=long, x="creature", y="damage", hue="kind",
                       order=creatures, hue_order=["observed", "true"],
                       split=True, palette=KIND_PALETTE, inner=None, width=0.8, ax=ax)

        # Scatter true damage points slightly right of centre
        rng = np.random.default_rng(42)
        for i, creature in enumerate(creatures):
            true_vals = sub[sub["creature"] == creature]["true_damage"].dropna()
            jitter = rng.uniform(0.05, 0.20, size=len(true_vals))
            ax.scatter(i + jitter, true_vals, color="black",
                       alpha=0.5, s=12, zorder=3)

        ax.set_title(rune.title(), fontsize=11)
        ax.set_xlabel("")
        ax.set_ylabel("Damage" if ax == axes[0][0] else "")
        tick_labels = [f"{c}\nn={len(sub[sub['creature']==c])}"
                       for c in creatures]
        ax.set_xticks(range(len(creatures)))
        ax.set_xticklabels(tick_labels, fontsize=8)
        ax.legend(title="", fontsize=8)

    plt.tight_layout()
    path = plots_dir / "true_damage.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_dmg_per_target(df: pd.DataFrame, plots_dir: Path) -> None:
    """Avg damage per target per attack, one box per rune (player 'you' only)."""
    rune_df = df[
        (df["player"] == "you") &
        df["source"].notna() &
        ~df["source"].str.contains("bomb", na=False) &
        ~df["kill"]
    ]
    if rune_df.empty:
        return

    atk = rune_df.groupby(["attack_id", "source"]).agg(
        total_dmg=("amount", "sum"),
        n_targets=("amount", "count"),
    ).reset_index()
    atk["dmg_per_target"] = atk["total_dmg"] / atk["n_targets"]

    runes = sorted(atk["source"].unique())
    if len(runes) < 2:
        return

    palette = {r: RUNE_COLORS.get(r, "#999999") for r in runes}
    fig, ax = plt.subplots(figsize=(max(6, len(runes) * 1.8), 5))
    sns.boxplot(data=atk, x="source", y="dmg_per_target", order=runes,
                hue="source", palette=palette, fliersize=0, width=0.5, legend=False, ax=ax)
    sns.stripplot(data=atk, x="source", y="dmg_per_target", order=runes,
                  color="black", alpha=0.2, size=2.5, jitter=True, ax=ax)

    for i, rune in enumerate(runes):
        sub = atk[atk["source"] == rune]
        ax.text(i, ax.get_ylim()[1] * 0.97,
                f"n={len(sub)}\nmean={sub['dmg_per_target'].mean():.0f}",
                ha="center", va="top", fontsize=9)

    ax.set_title("Damage per target per attack — you", fontsize=11)
    ax.set_xlabel("")
    ax.set_ylabel("Avg damage per target (per attack)")
    ax.set_xticks(range(len(runes)))
    ax.set_xticklabels([r.replace(" ", "\n") for r in runes])
    plt.tight_layout()
    path = plots_dir / "dmg_per_target_per_attack.png"
    plt.savefig(path, dpi=150)
    plt.close()
    print(f"  Saved {path}")


def _charm_proc_rates(df: pd.DataFrame) -> pd.DataFrame:
    """Return a DataFrame with charm proc rates per player × charm × creature.

    Each charm is assigned to a specific creature, so the denominator is
    eligible hits on that creature only (non-kill + kill-with-that-charm).
    """
    bonus = df["bonus"].fillna("")
    all_charms = sorted({c.lower() for b in bonus for c in _CHARM_RE.findall(b)})
    if not all_charms:
        return pd.DataFrame(columns=["player", "charm", "creature", "count", "eligible", "proc_pct"])

    rows = []
    for player, pdf in df[df["player"].notna()].groupby("player"):
        for charm in all_charms:
            has_charm = pdf["bonus"].fillna("").str.lower().str.contains(charm, regex=False)
            creatures = pdf[has_charm]["creature"].unique()
            for creature in creatures:
                cdf = pdf[pdf["creature"] == creature]
                has_charm_c = cdf["bonus"].fillna("").str.lower().str.contains(charm, regex=False)

                if charm in PER_ATTACK_CHARMS:
                    # Per-attack charm: one roll per attack_id that hits this creature.
                    # Eligible attacks: those with at least one non-kill hit OR a charm hit.
                    elig_ids = cdf[~cdf["kill"] | has_charm_c]["attack_id"].unique()
                    charm_ids = cdf[has_charm_c]["attack_id"].unique()
                    count = len(set(charm_ids) & set(elig_ids))
                    total_elig = len(elig_ids)
                    unit = "attacks"
                else:
                    eligible = cdf[~cdf["kill"] | has_charm_c]
                    count = int(has_charm_c[eligible.index].sum())
                    total_elig = len(eligible)
                    unit = "hits"

                rows.append({
                    "player":   player,
                    "charm":    charm,
                    "creature": creature,
                    "count":    count,
                    "eligible": total_elig,
                    "proc_pct": count / total_elig * 100 if total_elig > 0 else 0.0,
                    "unit":     unit,
                })
    return pd.DataFrame(rows) if rows else pd.DataFrame(
        columns=["player", "charm", "creature", "count", "eligible", "proc_pct", "unit"])


def print_charm_summary(df: pd.DataFrame) -> None:
    """Print charm proc rates and flat-damage verification per player."""
    rates = _charm_proc_rates(df)
    if rates.empty or rates["count"].sum() == 0:
        return

    print("=== Charm proc rates ===")
    for player, pdata in rates.groupby("player"):
        active = pdata[pdata["count"] > 0]
        if active.empty:
            continue
        print(f"\n  {player}:")
        for _, row in active.iterrows():
            print(f"    {row['charm']} on {row['creature']}: {row['proc_pct']:.1f}%  "
                  f"({int(row['count'])}/{int(row['eligible'])} eligible {row['unit']})")

    # Flat-damage verification for each charm
    print("\n  Damage consistency per charm (non-kill instances):")
    bonus = df["bonus"].fillna("")
    has_any_charm = bonus.str.contains(r'(?:\w[\w ]*charm)', case=False, regex=True)
    non_kill_charm = df[(~df["kill"]) & has_any_charm]
    all_charms = sorted({c.lower() for b in bonus for c in _CHARM_RE.findall(b)})
    for charm in all_charms:
        hits = non_kill_charm[non_kill_charm["bonus"].fillna("").str.lower()
                              .str.contains(charm, regex=False)]
        if hits.empty:
            continue
        vals = hits["amount"].unique()
        if len(vals) == 1:
            print(f"    {charm}: flat {int(vals[0])}  (n={len(hits)}, consistent)")
        else:
            print(f"    {charm}: variable  min={hits['amount'].min()}, "
                  f"max={hits['amount'].max()}, unique={len(vals)}  (n={len(hits)})")
    print()


def plot_charm_procs(df: pd.DataFrame, plots_dir: Path) -> None:
    """Bar chart of charm proc rates (%) per player."""
    rates = _charm_proc_rates(df)
    if rates.empty or rates["count"].sum() == 0:
        print("  No charm proc data to plot.")
        return

    active = rates[rates["count"] > 0].copy()
    # One bar group per (charm, creature) pair
    active["label"] = active.apply(
        lambda r: f"{r['charm'].replace(' charm', '')}\n({r['creature']})", axis=1)
    labels = active["label"].unique().tolist()
    # stable order: sort by charm then creature
    labels = sorted(set(active["label"]))
    players = sorted(active["player"].unique())
    n_players = len(players)
    n_labels = len(labels)

    fig, ax = plt.subplots(figsize=(max(6, n_labels * 1.8 * n_players), 5))
    x = np.arange(n_labels)
    width = 0.7 / n_players
    colors = sns.color_palette("muted", n_players)

    for i, player in enumerate(players):
        pdata = active[active["player"] == player].set_index("label")
        vals = [pdata.loc[lbl, "proc_pct"] if lbl in pdata.index else 0.0 for lbl in labels]
        bars = ax.bar(x + i * width - (n_players - 1) * width / 2, vals,
                      width=width * 0.9, label=player, color=colors[i], alpha=0.85)
        for bar, lbl in zip(bars, labels):
            h = bar.get_height()
            if h > 0:
                cnt = int(pdata.loc[lbl, "count"]) if lbl in pdata.index else 0
                ax.text(bar.get_x() + bar.get_width() / 2, h + 0.05,
                        f"n={cnt}", ha="center", va="bottom", fontsize=7)

    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("Proc rate (%)")
    ax.set_title("Charm proc rates per player")
    if n_players > 1:
        ax.legend()

    plt.tight_layout()
    path = plots_dir / "charm_procs.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_crit_rates(df: pd.DataFrame, plots_dir: Path) -> None:
    """Bar chart of crit rate per player per creature (per-attack, excl. kill-only attacks)."""
    data = df[df["player"].notna()].copy()
    players = sorted(data["player"].dropna().unique())
    if not players:
        return

    all_creatures = (data[~data["kill"]].groupby("creature")["amount"]
                     .sum().sort_values(ascending=False).index.tolist())
    palette = dict(zip(all_creatures, sns.color_palette("muted", len(all_creatures))))

    n = len(players)
    fig, axes = plt.subplots(1, n, figsize=(max(8, n * 7), 5), squeeze=False, sharey=True)
    fig.suptitle("Critical attack rate by creature per player", fontsize=14, y=1.01)

    for ax, player in zip(axes[0], players):
        pdf = data[data["player"] == player]
        creatures = [c for c in all_creatures if c in pdf["creature"].values]

        x_pos, colors_, labels_ = [], [], []
        for i, creature in enumerate(creatures):
            cdf = pdf[pdf["creature"] == creature]
            cdf_clean = cdf[~_proc_charm_mask(cdf)]
            atk = cdf_clean.groupby("attack_id").agg(
                any_crit=("critical", "all"),
            )
            elig = atk
            if len(elig) == 0:
                continue
            rate = elig["any_crit"].mean() * 100
            n_atk = len(elig)
            bar = ax.bar(i, rate, color=palette.get(creature, "#888888"), alpha=0.85, width=0.6)
            ax.text(i, rate + 0.3, f"{rate:.1f}%\nn={n_atk}",
                    ha="center", va="bottom", fontsize=7)
            x_pos.append(i)
            labels_.append(creature)

        ax.set_title(player, fontsize=11)
        ax.set_xticks(range(len(creatures)))
        ax.set_xticklabels(creatures, fontsize=8, rotation=15, ha="right")
        ax.set_xlabel("")
        ax.set_ylabel("Crit rate (%)" if ax == axes[0][0] else "")

    plt.tight_layout()
    path = plots_dir / "crit_rates.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


def plot_all_damage(df: pd.DataFrame, plots_dir: Path) -> None:
    """Box + strip of all damage (excl. kill hits) per creature, one subplot per player."""
    data = df[~df["kill"] & ~_proc_charm_mask(df)].copy()
    players = sorted(data["player"].dropna().unique())
    n = len(players)
    if n == 0:
        print("  No players to plot.")
        return

    # Consistent creature order and colour palette across all subplots
    all_creatures = data.groupby("creature")["amount"].sum().sort_values(ascending=False).index.tolist()
    palette = dict(zip(all_creatures, sns.color_palette("muted", len(all_creatures))))

    # Shared y-axis range
    y_max = data["amount"].max() * 1.05

    fig, axes = plt.subplots(1, n, figsize=(max(8, n * 7), 6), squeeze=False,
                             sharey=True)
    fig.suptitle("All damage by creature per player (excl. kill hits)", fontsize=14, y=1.01)

    for ax, player in zip(axes[0], players):
        sub = data[data["player"] == player]
        # Keep global creature order but only show creatures this player hit
        creatures = [c for c in all_creatures if c in sub["creature"].values]

        sns.boxplot(data=sub, x="creature", y="amount", order=creatures,
                    hue="creature", palette=palette, legend=False, ax=ax,
                    fliersize=0, width=0.5)
        sns.stripplot(data=sub, x="creature", y="amount", order=creatures,
                      color="black", alpha=0.2, size=2, jitter=True, ax=ax)

        ax.set_title(player, fontsize=11)
        ax.set_xlabel("")
        ax.set_ylabel("Damage" if ax == axes[0][0] else "")
        ax.set_ylim(0, y_max)
        tick_labels = [f"{c}\nn={len(sub[sub['creature']==c])}, μ={sub[sub['creature']==c]['amount'].mean():.0f}"
                       for c in creatures]
        ax.set_xticks(range(len(creatures)))
        ax.set_xticklabels(tick_labels, fontsize=8)

    plt.tight_layout()
    path = plots_dir / "all_damage.png"
    plt.savefig(path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Saved {path}")


# ── Skip detection ─────────────────────────────────────────────────────────────

def find_skips(entries: list[dict]) -> list[dict]:
    damage_frames = {}
    for e in entries:
        if e["type"] in DAMAGE_TYPES:
            frame = e["frame"]
            if frame == 0:
                continue  # always a full crop of pre-recording content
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

def add_spell_sources(
    df: pd.DataFrame,
    video_path: str,
    spell_glyphs: list,
    cache_path: Path | None = None,
    calibration_path: str = "calibration.json",
) -> pd.DataFrame:
    """Detect spell casts for no-source damage rows and back-fill the source column.

    For each unique frame where player=="you" and source is None, seeks to that
    frame in the video, runs detect_spell_cast(), and maps the result back onto
    all matching rows.

    Uses the spell_region from calibration_path if available.  Applies the
    global spell cooldown (GLOBAL_SPELL_COOLDOWN_SECONDS) after detection to
    discard stale on-screen text from a previous cast.

    Results are cached to cache_path (spells.json) so the video scan only runs once.
    """
    target_mask = (df["player"] == "you") & (df["source"].isna())
    target_frames = sorted(df.loc[target_mask, "frame"].unique())
    if not target_frames:
        return df

    # Load spell region from calibration
    region: tuple[int, int, int, int] | None = None
    try:
        with open(calibration_path) as f:
            cal = json.load(f)
        sr = cal.get("spell_region")
        if sr:
            region = (sr["x"], sr["y"], sr["x"] + sr["w"], sr["y"] + sr["h"])
            print(f"Spell region from calibration: {region}")
    except (FileNotFoundError, KeyError, json.JSONDecodeError):
        print("Warning: could not load spell_region from calibration; using default region.")

    fps: float | None = None

    # Load from cache if available
    if cache_path is not None and cache_path.exists():
        raw = json.loads(cache_path.read_text())
        if isinstance(raw, dict) and raw:
            spell_map: dict[int, str] = {int(k): v for k, v in raw.items()}
            print(f"Loaded {len(spell_map)} spell detections from {cache_path.name}")
        else:
            spell_map = {}
    else:
        cap = cv2.VideoCapture(str(video_path))
        fps = cap.get(cv2.CAP_PROP_FPS)
        spell_map = {}
        n = len(target_frames)
        print(f"Detecting spells for {n} unique frames...")
        for i, frame_num in enumerate(target_frames, 1):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(frame_num))
            ret, frame_img = cap.read()
            if not ret:
                continue
            spell = detect_spell_cast(frame_img, spell_glyphs, region=region)
            if spell:
                spell_map[int(frame_num)] = spell
            if i % 500 == 0 or i == n:
                print(f"  {i}/{n} — {len(spell_map)} spells detected so far")
        cap.release()

        if cache_path is not None:
            cache_path.write_text(json.dumps(spell_map, indent=2))
            print(f"Saved spell cache to {cache_path.name}")

    # Apply global cooldown: after a damage spell fires no new spell can fire for 1.9s.
    # Non-damage spells (heals, buffs) are dropped entirely — they don't affect
    # attribution or the cooldown timer, and including them would cause false
    # positives where a damage spell glyph matches stale non-damage text.
    if spell_map:
        if fps is None:
            _cap = cv2.VideoCapture(str(video_path))
            fps = _cap.get(cv2.CAP_PROP_FPS) or 60.0
            _cap.release()
        cooldown_frames = int(GLOBAL_SPELL_COOLDOWN_SECONDS * fps)
        sorted_fns = sorted(spell_map.keys())
        last_fn = -cooldown_frames - 1
        filtered: dict[int, str] = {}
        discarded = 0
        for fn in sorted_fns:
            spell = spell_map[fn]
            if spell not in DAMAGE_SPELLS:
                continue  # non-damage spell: drop, does not reset cooldown
            if fn - last_fn > cooldown_frames:
                filtered[fn] = spell
                last_fn = fn
            else:
                discarded += 1
        if discarded:
            print(f"Cooldown filter: discarded {discarded} stale detection(s) "
                  f"(within {GLOBAL_SPELL_COOLDOWN_SECONDS}s of prior cast).")
        spell_map = filtered

    if spell_map:
        rows_to_fill = target_mask & df["frame"].isin(spell_map)
        df.loc[rows_to_fill, "source"] = df.loc[rows_to_fill, "frame"].map(
            lambda f: spell_map.get(int(f))
        )
        print(f"Attributed {rows_to_fill.sum()} damage rows to {len(spell_map)} spell casts.\n")
    else:
        print("No spells detected.\n")

    return df


def main():
    parser = argparse.ArgumentParser(description="Analyse combat data")
    parser.add_argument("video", help="Path to the video file (used to derive output dir)")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--calibration", default="calibration.json", help="Calibration file")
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

    # ── Spell attribution ──
    spell_glyphs = load_spell_glyphs(damage_only=False)
    spells_cache = output_dir / "spells.json"
    df = add_spell_sources(df, args.video, spell_glyphs, cache_path=spells_cache,
                           calibration_path=args.calibration)

    df_norm = _normalise_players(df)

    kills = df[df["kill"]]["creature"].value_counts()
    total_kills = kills.sum()
    print(f"Damage log: {len(df)} hits, {df['attack_id'].nunique()} attacks, {total_kills} kills\n")
    print("Creatures killed:")
    for creature, count in kills.items():
        print(f"  {creature}: {count}")
    print()

    for player, pdf in df_norm[df_norm["player"].notna()].groupby("player"):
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

    # ── Charm summary ──
    print_charm_summary(df_norm[df_norm["player"].notna()].copy())

    # ── Resistances + true damage ──
    rune_df = df[df["source"].notna() & ~df["source"].str.contains("bomb", na=False) & ~df["kill"] & ~_proc_charm_mask(df)]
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
        df_plot = df_norm[df_norm["player"].notna()].copy()
        plot_all_damage(df_plot, plots_dir)
        plot_crit_rates(df_plot, plots_dir)
        plot_charm_procs(df_plot, plots_dir)
        plot_rune_damage(df, plots_dir)
        plot_creature_healing(entries, plots_dir)
        plot_mana_drain(entries, plots_dir)
        plot_dmg_per_target(df, plots_dir)
        if "true_damage" in df.columns:
            plot_true_damage(df, plots_dir)


if __name__ == "__main__":
    main()
