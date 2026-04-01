"""
Build a damage summary table from battle_log.json and spell_log.json.

Usage:
    python damage_summary.py <video_path>
    python damage_summary.py <video_path> [--output-dir output/<video>/]

Produces output/<video>/damage.csv.
"""

import argparse
import bisect
import json
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DAMAGE_TYPES = {"damage_dealt", "damage_dealt_by_player"}
EXP_GAINED   = "experience_gained"

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower", "thunderstorm",
    "sudden death", "energy bomb",
}

RUNE_ATTRIBUTION_FRAMES  = 12  # max frames between item_use and damage
SPELL_ATTRIBUTION_FRAMES = 0   # spells and their damage appear on the same frame

_NON_DAMAGE_SPELLS = {"exori kor", "exori moe"}

_CHARM_RE = re.compile(r'(\w[\w ]*charm)', re.IGNORECASE)

MIN_DAMAGE = 50  # drop hits ≤ this (DoT ticks / negligible hits)

RUNE_ELEMENT: dict[str, str] = {
    "great fireball": "fire",
    "avalanche":      "ice",
    "stone shower":   "earth",
    "thunderstorm":   "energy",
    "sudden death":   "death",
    "energy bomb":    "energy",
}

EXPOSE_WEAKNESS_BONUS = 0.04  # flat boost to creature's elemental sensitivity


# ---------------------------------------------------------------------------
# Damage table builder
# ---------------------------------------------------------------------------

def build_damage_table(entries: list[dict]) -> pd.DataFrame:
    """Build one row per damage hit from battle_log entries.

    damage_id groups by frame only — all hits on the same frame share an ID,
    since same-frame hits must come from the same source (rune or spell).
    """
    rows = []
    damage_id   = 0
    prev_frame  = None

    pending_rune: str | None = None
    pending_frame: int = 0
    rune_attributed_frame: int | None = None

    for e in entries:
        if e["type"] == "item_use":
            item = e.get("item", "").lower().rstrip(". '\"")
            matched_rune = next((r for r in DAMAGE_RUNES if r in item), None)
            if matched_rune:
                pending_rune  = matched_rune
                pending_frame = e["frame"]
            else:
                pending_rune = None

        if e["type"] not in DAMAGE_TYPES:
            if e["type"] == EXP_GAINED and rows:
                rows[-1]["kill"] = True
            continue

        player = "you" if e["type"] == "damage_dealt" else e.get("player", "unknown")
        frame  = e["frame"]

        # Clear rune attribution tracking when moving to a new frame.
        # Only wipe pending_rune if it was set before (or at) the last
        # attributed frame — meaning it's the rune that was already consumed.
        # If it was set after, a new rune was used and should be kept.
        if rune_attributed_frame is not None and frame != rune_attributed_frame:
            if pending_frame <= rune_attributed_frame:
                pending_rune = None
            rune_attributed_frame = None

        # Rune attribution
        source: str | None = None
        if player == "you" and pending_rune is not None:
            if 0 <= frame - pending_frame <= RUNE_ATTRIBUTION_FRAMES:
                source                = pending_rune
                rune_attributed_frame = frame
            else:
                pending_rune = None

        # New damage_id when frame changes
        if frame != prev_frame:
            damage_id += 1
            prev_frame = frame

        bonus   = e.get("bonus") or ""
        bonus_l = bonus.lower()
        charms  = _CHARM_RE.findall(bonus)

        rows.append({
            "damage_id": damage_id,
            "frame":     frame,
            "timestamp": e["timestamp"],
            "game_time": e["game_time"],
            "player":    player,
            "creature":  e["creature"],
            "amount":    e["amount"],
            "critical":  e.get("critical", False),
            "source":    source,
            "kill":      False,
            "bonus_raw": bonus or None,
            "is_bounty": "bounty" in bonus_l,
            "is_prey":   "prey"   in bonus_l,
            "is_exposed": "expose" in bonus_l,
            "charms":    ", ".join(charms) if charms else None,
        })

    df = pd.DataFrame(rows)
    df = df[df["amount"] > MIN_DAMAGE].reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# Spell attribution
# ---------------------------------------------------------------------------

def _assign_spell_sources(df: pd.DataFrame, spell_entries: list[dict]) -> pd.DataFrame:
    """Assign damage spells from spell_log to unassigned 'you' attacks.

    Only considers exevo/exori spells, excluding _NON_DAMAGE_SPELLS.
    With SPELL_ATTRIBUTION_FRAMES=0, only exact same-frame matches are used.
    """
    spell_by_frame: dict[int, list[str]] = defaultdict(list)
    for e in spell_entries:
        spell = e.get("spell", "").lower().strip()
        if spell in _NON_DAMAGE_SPELLS:
            continue
        if spell.startswith("exevo") or spell.startswith("exori"):
            spell_by_frame[e["frame"]].append(spell)

    if not spell_by_frame:
        return df

    sorted_frames = sorted(spell_by_frame)

    def _nearest(frame: int) -> str | None:
        lo = bisect.bisect_left(sorted_frames,  frame - SPELL_ATTRIBUTION_FRAMES)
        hi = bisect.bisect_right(sorted_frames, frame + SPELL_ATTRIBUTION_FRAMES)
        candidates = sorted_frames[lo:hi]
        if not candidates:
            return None
        nearest = min(candidates, key=lambda f: abs(f - frame))
        return spell_by_frame[nearest][0]

    mask = (df["player"] == "you") & (df["source"].isna())
    df = df.copy()
    df.loc[mask, "source"] = df.loc[mask, "frame"].apply(_nearest)
    return df


# ---------------------------------------------------------------------------
# Spell source normalisation
# ---------------------------------------------------------------------------

def _normalise_spell_sources(df: pd.DataFrame, spell_list: list[dict]) -> pd.DataFrame:
    """Fuzzy-match OCR'd spell words to canonical spell words from spells.json.

    Exact matches pass through unchanged. Unrecognised spell words are matched
    against all known spell words (SequenceMatcher threshold 0.75). Rune sources
    are left untouched.
    """
    spell_words = {s["words"] for s in spell_list if s.get("words")}
    cache: dict[str, str] = {}

    def _normalise(source: str) -> str:
        if source in DAMAGE_RUNES or source in spell_words:
            return source
        if source in cache:
            return cache[source]
        best, best_score = source, 0.0
        for word in spell_words:
            score = SequenceMatcher(None, source, word).ratio()
            if score > best_score:
                best_score = score
                best = word
        result = best if best_score >= 0.75 else source
        cache[source] = result
        return result

    df = df.copy()
    mask = df["source"].notna()
    df.loc[mask, "source"] = df.loc[mask, "source"].apply(_normalise)
    return df


# ---------------------------------------------------------------------------
# Creature resistances + true damage
# ---------------------------------------------------------------------------

def _fetch_resistances(creatures: set[str]) -> dict[str, dict[str, float]]:
    """Fetch elemental resistances for all creatures from TibiaWiki."""
    from fetch_wiki_api import fetch_creature_resistance

    print(f"Fetching resistances for {len(creatures)} creature(s) from TibiaWiki...")
    result = {}
    for name in sorted(creatures):
        result[name] = fetch_creature_resistance(name)
        print(f"  {name}: {result[name]}")
    return result


def _add_true_damage(
    df: pd.DataFrame,
    resistances: dict[str, dict[str, float]],
    spell_list: list[dict],
) -> pd.DataFrame:
    """Add a 'true_damage' column: elemental-corrected damage.

    true_damage = amount / effective_resistance, where effective_resistance
    is the creature's fractional modifier for the source's element (e.g. 0.70).
    Expose Weakness adds EXPOSE_WEAKNESS_BONUS to the resistance fraction.
    Rows with unknown source, element, or resistance are left as NaN.
    """
    # Build source → element map from runes and spells
    elem_map: dict[str, str] = {rune: elem for rune, elem in RUNE_ELEMENT.items()}
    for s in spell_list:
        if s.get("words") and s.get("element"):
            elem_map[s["words"]] = s["element"].lower()

    true_dmg = []
    for _, row in df.iterrows():
        source = row["source"]
        if not source or (isinstance(source, float)):
            true_dmg.append(float("nan"))
            continue

        element = elem_map.get(source)
        if not element:
            true_dmg.append(float("nan"))
            continue

        base_resist = resistances.get(row["creature"], {}).get(element)
        if base_resist is None:
            true_dmg.append(float("nan"))
            continue

        eff_resist = base_resist + (EXPOSE_WEAKNESS_BONUS if row["is_exposed"] else 0.0)
        true_dmg.append(row["amount"] / eff_resist if eff_resist > 0 else float("nan"))

    df = df.copy()
    df["true_damage"] = true_dmg
    return df


# ---------------------------------------------------------------------------
# Player normalisation
# ---------------------------------------------------------------------------

def _normalise_players(df: pd.DataFrame, min_hits: int = 500) -> pd.DataFrame:
    """Merge OCR variants of the same player name; drop low-activity players.

    Canonical name = most frequent variant in each fuzzy group (threshold 0.75).
    Players with fewer than min_hits total hits are mapped to None (except 'you').
    """
    counts = df["player"].value_counts()
    names  = list(counts.index)

    groups:  dict[str, list[str]] = {}
    mapping: dict[str, str]       = {}

    for name in names:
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


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Build damage summary table")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default: output/<video_name>/)")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name

    battle_path = output_dir / "battle_log.json"
    spell_path  = output_dir / "spell_log.json"
    spells_path = Path(__file__).parent / "spells.json"

    with open(battle_path) as f:
        entries = json.load(f)

    spell_entries = []
    if spell_path.exists():
        with open(spell_path) as f:
            spell_entries = json.load(f)

    spell_list = []
    if spells_path.exists():
        with open(spells_path) as f:
            spell_list = json.load(f)

    # Build table
    df = build_damage_table(entries)
    if df.empty:
        print("No damage entries found.")
        return

    # Spell attribution
    before = int(df["source"].isna().sum())
    df = _assign_spell_sources(df, spell_entries)
    after  = int(df["source"].isna().sum())
    print(f"Spell attribution: {before - after} assigned, {after} still unassigned")

    # Normalise OCR'd spell words to canonical names from spells.json
    if spell_list:
        df = _normalise_spell_sources(df, spell_list)

    # Player normalisation
    df = _normalise_players(df)
    df = df[df["player"].notna()].reset_index(drop=True)

    # Creature resistances + true damage
    creatures = set(df["creature"].dropna().unique())
    resistances = _fetch_resistances(creatures)
    df = _add_true_damage(df, resistances, spell_list)

    # Summary
    n_ids = df["damage_id"].nunique()
    print(f"\n{len(df)} hits across {n_ids} damage events")
    print("\nHits by player:")
    for player, count in df["player"].value_counts().items():
        print(f"  {player}: {count}")
    print("\nHits by creature:")
    for creature, count in df["creature"].value_counts().items():
        print(f"  {creature}: {count}")

    out_path = output_dir / "damage.csv"
    df.to_csv(out_path, index=False)
    print(f"\nSaved → {out_path}")


if __name__ == "__main__":
    main()
