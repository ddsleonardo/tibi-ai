"""
One-time backfill of the global stats DB from existing per-video CSVs.

Walks output/*/ and ingests every damage.csv + loot.csv into output/tibiai.db,
so hunts processed before the DB existed become queryable without re-running the
pipeline. Idempotent — safe to re-run (each video's rows are replaced, not
duplicated).

Usage:
    python scripts/backfill_db.py
"""

import json
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from damage_summary import build_healing_table, build_mana_drain_table  # noqa: E402
from lib import db  # noqa: E402

OUTPUT_ROOT = REPO_ROOT / "output"


def _read_json(path: Path):
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def main() -> None:
    if not OUTPUT_ROOT.exists():
        print(f"No output dir at {OUTPUT_ROOT}")
        return

    videos = 0
    for video_dir in sorted(p for p in OUTPUT_ROOT.iterdir() if p.is_dir()):
        stem = video_dir.name
        damage_csv = video_dir / "damage.csv"
        loot_csv = video_dir / "loot.csv"
        if not damage_csv.exists() and not loot_csv.exists():
            continue

        print(f"{stem}:")
        if damage_csv.exists():
            df = pd.read_csv(damage_csv)
            n = db.ingest_damage(stem, df)
            print(f"  damage: {n} rows")
        if loot_csv.exists():
            df = pd.read_csv(loot_csv)
            n = db.ingest_loot(stem, df)
            print(f"  loot:   {n} rows")
        # Hunts processed before healing.csv / mana_drain.csv existed still have
        # their battle log — rebuild those rows from it, the way damage_summary
        # does.
        entries = _read_json(video_dir / "battle_log.json")
        if entries is not None:
            summons = _read_json(video_dir / "summons.json") or []
            heals = build_healing_table(entries, exclude=summons)
            n = db.ingest_healing(stem, heals)
            print(f"  heals:  {n} rows")
            drains = build_mana_drain_table(entries, exclude=summons)
            n = db.ingest_mana_drain(stem, drains)
            print(f"  drains: {n} rows")
        videos += 1

    print(f"\nBackfilled {videos} video(s) → {db.DB_PATH}")


if __name__ == "__main__":
    main()
