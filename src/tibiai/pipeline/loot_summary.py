"""
Build a loot table from loot_log.json.

Reads output/<video>/loot_log.json (produced by postprocess.py) and writes
output/<video>/loot.csv — one row per dropped item, plus one
item="nothing", count=0 row for empty drops so the per-creature kill count is
just the number of distinct loot_id values per creature.

Usage:
    python loot_summary.py <video_path>
    python loot_summary.py <video_path> [--output-dir output/<video>/]
"""

import argparse
import json
import re
from pathlib import Path

import pandas as pd

from tibiai.paths import ITEMS_JSON
from tibiai.paths import output_dir as output_dir_for

# ---------------------------------------------------------------------------
# Items index
# ---------------------------------------------------------------------------

def _load_items_index(items_path: Path) -> dict[str, str]:
    """Return a single index mapping {lowercase_form: canonical_singular}.

    Includes both the singular `name` and the `plural` (when set), so a parsed
    drop like "platinum coins" or "platinum coin" both resolve to the same
    canonical item.
    """
    if not items_path.exists():
        print(f"[warn] {items_path} not found — items will be stored raw.")
        return {}
    with open(items_path) as f:
        items = json.load(f)
    index: dict[str, str] = {}
    for it in items:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        lname = name.lower()
        index.setdefault(lname, lname)
        plural = it.get("plural")
        if plural:
            index.setdefault(plural.strip().lower(), lname)
    print(f"  {len(items)} items loaded ({len(index)} indexed forms)")
    return index


def _normalize_item(raw: str, index: dict[str, str]) -> str:
    """Strip articles, lowercase, look up in items index. Returns canonical
    singular name, or the cleaned raw string if no match."""
    s = raw.strip().rstrip(".,")
    s = re.sub(r"^(?:a|an)\s+", "", s, flags=re.IGNORECASE)
    s = s.lower().strip()
    if not s:
        return s
    if s in index:
        return index[s]
    # Naive de-pluralization: drop trailing 's' and retry. Catches items where
    # TibiaWiki has no `plural` field (e.g. "gold coin").
    if s.endswith("s") and s[:-1] in index:
        return index[s[:-1]]
    return s


# ---------------------------------------------------------------------------
# Item parsing
# ---------------------------------------------------------------------------

_LEADING_COUNT = re.compile(r"^(\d+)\s+(.+)$")


def _parse_loot_items(items_str: str, index: dict[str, str]) -> list[dict]:
    """Split a comma-separated items list into structured drops.

    Each element is one of:
      - "nothing"            → returns one entry with item="nothing", count=0
      - "a/an <item>"        → count=1
      - "<N> <items>"        → count=N (item is plural, normalized to singular)

    Unknown items are still recorded (item = cleaned raw text) so they show up
    in loot.csv and can be diagnosed.
    """
    pieces = [p.strip() for p in items_str.split(",") if p.strip()]
    out: list[dict] = []
    for raw in pieces:
        cleaned = raw.rstrip(".,").strip()
        if cleaned.lower() == "nothing":
            out.append({"item": "nothing", "count": 0, "raw_item": raw})
            continue
        m = _LEADING_COUNT.match(cleaned)
        if m:
            count = int(m.group(1))
            name = _normalize_item(m.group(2), index)
        else:
            count = 1
            name = _normalize_item(cleaned, index)
        out.append({"item": name, "count": count, "raw_item": raw})
    return out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def build_loot_table(entries: list[dict], items_index: dict[str, str]) -> pd.DataFrame:
    """Convert loot_log.json entries into a flat per-drop DataFrame."""
    rows: list[dict] = []
    unknown_warned: set[str] = set()
    for loot_id, e in enumerate(entries):
        items_str = e.get("items")
        creature  = e.get("creature")
        if not items_str:
            continue
        for drop in _parse_loot_items(items_str, items_index):
            # Track items we couldn't normalize: when item still equals the
            # cleaned raw form rather than a known canonical name.
            if drop["item"] != "nothing" and drop["item"] not in items_index.values():
                key = drop["item"]
                if key not in unknown_warned and len(unknown_warned) < 30:
                    unknown_warned.add(key)
                    print(f"[warn] unknown item '{drop['raw_item']}' (parsed as '{drop['item']}')")
            rows.append({
                "loot_id":   loot_id,
                "frame":     e.get("frame"),
                "timestamp": e.get("timestamp"),
                "game_time": e.get("game_time"),
                "creature":  creature,
                "item":      drop["item"],
                "count":     drop["count"],
                "raw_item":  drop["raw_item"],
            })
    if not rows:
        return pd.DataFrame(columns=[
            "loot_id", "frame", "timestamp", "game_time", "creature",
            "item", "count", "raw_item",
        ])
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description="Build loot.csv from loot_log.json")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else output_dir_for(video_name)

    loot_path = output_dir / "loot_log.json"
    if not loot_path.exists():
        print(f"ERROR: {loot_path} not found. Run postprocess.py first.")
        return

    with open(loot_path) as f:
        entries = json.load(f)
    print(f"Loaded {len(entries)} loot entries from {loot_path}")

    items_index = _load_items_index(ITEMS_JSON)

    df = build_loot_table(entries, items_index)
    if df.empty:
        print("No loot rows produced.")
        return

    n_kills = df["loot_id"].nunique()
    print(f"\n{n_kills} loot events across {df['creature'].nunique()} creatures")
    print("\nKills per creature:")
    for creature, count in df.drop_duplicates("loot_id")["creature"].value_counts().items():
        print(f"  {creature}: {count}")

    out_path = output_dir / "loot.csv"
    df.to_csv(out_path, index=False)
    print(f"\nSaved → {out_path}")

    from tibiai.core import db
    n = db.ingest_loot(video_name, df)
    print(f"Ingested {n} loot rows into {db.DB_PATH}")


if __name__ == "__main__":
    main()
