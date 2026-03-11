"""
Analyse combat data from clean_log.json.

Usage:
    python analyse.py <video_path> [--output-dir output/<video>/]
"""

import argparse
import json
from pathlib import Path

import pandas as pd


DAMAGE_TYPES = {"damage_dealt", "damage_dealt_by_player"}
EXP_GAINED = "experience_gained"

# Rune item names (substring match) that deal immediate damage
DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower", "thunderstorm", "sudden death",
}

# Max frames between a rune use and its attributed hits (observed max is 20 at 60fps)
RUNE_ATTRIBUTION_FRAMES = 30


def build_damage_df(entries: list[dict]) -> pd.DataFrame:
    """Build a DataFrame of all damage dealt events with attack_id grouping."""
    rows = []
    attack_id = 0
    prev_frame = None
    prev_player = None

    # Track the most recently used damage rune for source attribution.
    # Only hits on the first damage frame after the rune are attributed.
    pending_rune: str | None = None
    pending_frame: int = 0
    rune_attributed_frame: int | None = None  # frame where rune hits land

    for e in entries:
        # A skip frame (status="full") means we lost continuity — any pending
        # rune attribution is no longer trustworthy.
        if e.get("status") == "full":
            pending_rune = None

        # Update pending rune on any damage-rune use
        if e["type"] == "item_use":
            item = e.get("item", "").lower().rstrip(". ")
            if any(r in item for r in DAMAGE_RUNES):
                pending_rune = item  # normalised, no trailing punct
                pending_frame = e["frame"]

        if e["type"] not in DAMAGE_TYPES:
            if e["type"] == EXP_GAINED and rows:
                rows[-1]["kill"] = True
            continue

        player = "you" if e["type"] == "damage_dealt" else e.get("player", "unknown")
        frame = e["frame"]

        # Attribute to pending rune if it's our damage and within the window.
        # All hits on the same frame are attributed; clear when frame advances.
        if rune_attributed_frame is not None and frame != rune_attributed_frame:
            pending_rune = None
            rune_attributed_frame = None

        source: str | None = None
        if player == "you" and pending_rune is not None:
            if 0 < frame - pending_frame <= RUNE_ATTRIBUTION_FRAMES:
                source = pending_rune
                rune_attributed_frame = frame
            else:
                pending_rune = None  # window expired

        # Same frame + same player = same attack (area spell)
        if frame != prev_frame or player != prev_player:
            attack_id += 1
            prev_frame = frame
            prev_player = player

        bonus = e.get("bonus") or ""
        bonus_l = bonus.lower()
        charm_parts = [p.strip("() ") for p in bonus.split(",") if "charm" in p.lower()]
        charm = charm_parts[0] if charm_parts else None
        rows.append({
            "attack_id": attack_id,
            "timestamp": e["timestamp"],
            "game_time": e["game_time"],
            "frame": frame,
            "player": player,
            "creature": e["creature"],
            "amount": e["amount"],
            "critical": e.get("critical", False),
            "bonus": bonus or None,
            "is_bounty": "bounty" in bonus_l,
            "is_prey": "prey" in bonus_l,
            "is_exposed": "expose" in bonus_l,
            "charm": charm,
            "source": source,
            "kill": False,
        })

    return pd.DataFrame(rows)


def find_skips(entries: list[dict]) -> list[dict]:
    """Find potential message skips between consecutive server log frames.

    A "server log frame" is one that contains at least one damage message.
    A skip is when a server log frame has status="full" (no overlap found),
    meaning we may have missed messages between it and the previous server log frame.
    """
    # Collect server log frames: frames that have at least one damage entry
    damage_frames = {}
    for e in entries:
        if e["type"] in DAMAGE_TYPES:
            frame = e["frame"]
            if frame not in damage_frames:
                damage_frames[frame] = {
                    "frame": frame,
                    "timestamp": e["timestamp"],
                    "game_time": e["game_time"],
                    "status": e.get("status", "new"),
                }

    sorted_frames = sorted(damage_frames.values(), key=lambda x: x["frame"])

    skips = []
    for i in range(1, len(sorted_frames)):
        curr = sorted_frames[i]
        prev = sorted_frames[i - 1]
        if curr["status"] == "full":
            skips.append({
                "frame": curr["frame"],
                "timestamp": curr["timestamp"],
                "game_time": curr["game_time"],
                "prev_frame": prev["frame"],
                "prev_timestamp": prev["timestamp"],
                "frame_gap": curr["frame"] - prev["frame"],
            })

    return skips


def main():
    parser = argparse.ArgumentParser(description="Analyse combat data")
    parser.add_argument("video", help="Path to the video file (used to derive output dir)")
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name

    with open(output_dir / "clean_log.json") as f:
        entries = json.load(f)

    # --- Damage analysis ---
    df = build_damage_df(entries)

    if df.empty:
        print("No damage entries found.")
        return

    # Save full damage log
    damage_path = output_dir / "damage.csv"
    df.to_csv(damage_path, index=False)
    print(f"Damage log: {len(df)} hits, {df['attack_id'].nunique()} attacks")
    print(f"Saved to {damage_path}")
    print()

    # Summary per player
    for player, pdf in df.groupby("player"):
        total = pdf["amount"].sum()
        crits = pdf["critical"].sum()
        attacks = pdf["attack_id"].nunique()
        targets = pdf.groupby("attack_id")["creature"].count()
        avg_targets = targets.mean()
        print(f"--- {player} ---")
        print(f"  Total damage: {total:,}")
        print(f"  Hits: {len(pdf)} | Attacks: {attacks} | Avg targets/attack: {avg_targets:.1f}")
        print(f"  Criticals: {crits} ({crits/len(pdf)*100:.1f}%)")
        print(f"  Avg hit: {pdf['amount'].mean():,.0f} | Max hit: {pdf['amount'].max():,}")
        print()

    # --- Skip detection ---
    skips = find_skips(entries)
    skips_path = output_dir / "skips.json"
    with open(skips_path, "w") as f:
        json.dump(skips, f, indent=2)

    if skips:
        print(f"Potential skips: {len(skips)} (saved to {skips_path})")
        for s in skips:
            print(f"  frame {s['prev_frame']} ({s['prev_timestamp']}) -> {s['frame']} ({s['timestamp']}) gap={s['frame_gap']} frames")
        print()
    else:
        print("No potential skips detected.")
        print()


if __name__ == "__main__":
    main()
