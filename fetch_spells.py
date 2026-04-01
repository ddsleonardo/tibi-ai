"""
Fetch spell data from TibiaWiki and save a lookup table to spells.json.

Usage:
    python fetch_spells.py [--output spells.json]

Run this once, then re-run whenever a game update adds new spells.
The generated spells.json is a static reference file consumed by other modules:

    import json
    with open("spells.json") as f:
        SPELL_BY_WORDS = {s["words"]: s for s in json.load(f) if s.get("words")}
"""

import argparse
import json
import urllib.request
from pathlib import Path

API_URL = "https://tibiawiki.dev/api/spells?expand=true"


def fetch_spells(url: str = API_URL) -> list[dict]:
    """Fetch spell list from TibiaWiki and return normalised records."""
    with urllib.request.urlopen(url) as resp:
        raw = json.loads(resp.read())

    spells = []
    for entry in raw:
        words = entry.get("words") or ""
        basepower_raw = entry.get("basepower")
        try:
            basepower = int(basepower_raw) if basepower_raw else None
        except (ValueError, TypeError):
            basepower = None

        spells.append({
            "name":      entry.get("name"),
            "words":     words.lower().strip() or None,
            "element":   entry.get("damagetype") or None,
            "basepower": basepower,
            "subclass":  entry.get("subclass") or None,
        })

    return spells


def main():
    parser = argparse.ArgumentParser(description="Fetch TibiaWiki spell lookup table")
    parser.add_argument("--output", default="spells.json",
                        help="Output path (default: spells.json)")
    args = parser.parse_args()

    print(f"Fetching spells from {API_URL} ...")
    spells = fetch_spells()

    out_path = Path(args.output)
    with open(out_path, "w") as f:
        json.dump(spells, f, indent=2)

    attack      = [s for s in spells if s["subclass"] == "Attack"]
    with_elem   = [s for s in attack  if s["element"]]
    with_words  = [s for s in attack  if s["words"]]

    print(f"Saved {len(spells)} spells → {out_path}")
    print(f"  {len(attack)} attack spells")
    print(f"  {len(with_elem)} attack spells with element info")
    print(f"  {len(with_words)} attack spells with cast words")


if __name__ == "__main__":
    main()
