"""
Fetch reference data from TibiaWiki API.

Usage:
    python fetch_wiki_api.py [--output spells.json]

Saves spells.json at the project root. Re-run when the game updates.
The generated spells.json is consumed by other modules:

    import json
    with open("spells.json") as f:
        SPELL_BY_WORDS = {s["words"]: s for s in json.load(f) if s.get("words")}

Creature resistances are fetched on demand via fetch_creature_resistance()
and cached by the caller.
"""

import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path

SPELLS_URL    = "https://tibiawiki.dev/api/spells?expand=true"
CREATURES_URL = "https://tibiawiki.dev/api/creatures/"

# TibiaWiki API field names for each damage element
ELEMENT_FIELD: dict[str, str] = {
    "fire":     "fireDmgMod",
    "ice":      "iceDmgMod",
    "energy":   "energyDmgMod",
    "earth":    "earthDmgMod",
    "death":    "deathDmgMod",
    "holy":     "holyDmgMod",
    "physical": "physicalDmgMod",
}


def _parse_mod(value: str) -> float | None:
    """Parse '70%' or '100%?' → 0.70. Returns None on failure."""
    if not value:
        return None
    v = str(value).strip().rstrip("?%")
    try:
        return float(v) / 100.0
    except ValueError:
        return None


def fetch_spells(url: str = SPELLS_URL) -> list[dict]:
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


def fetch_creature_resistance(name: str, timeout: int = 10) -> dict[str, float]:
    """Fetch elemental resistances for one creature from TibiaWiki.

    Returns {element: fraction} e.g. {"fire": 0.70, "ice": 1.10}.
    Returns an empty dict if the creature cannot be fetched.
    """
    url = CREATURES_URL + urllib.parse.quote(name)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read())
        return {
            elem: parsed
            for elem, field in ELEMENT_FIELD.items()
            if (parsed := _parse_mod(data.get(field, ""))) is not None
        }
    except Exception as exc:
        print(f"  WARNING: could not fetch '{name}': {exc}")
        return {}


def main():
    parser = argparse.ArgumentParser(description="Fetch TibiaWiki reference data")
    parser.add_argument("--output", default="spells.json",
                        help="Spell lookup output path (default: spells.json)")
    args = parser.parse_args()

    print(f"Fetching spells from {SPELLS_URL} ...")
    spells = fetch_spells()

    out_path = Path(args.output)
    with open(out_path, "w") as f:
        json.dump(spells, f, indent=2)

    attack     = [s for s in spells if s["subclass"] == "Attack"]
    with_elem  = [s for s in attack if s["element"]]
    with_words = [s for s in attack if s["words"]]

    print(f"Saved {len(spells)} spells → {out_path}")
    print(f"  {len(attack)} attack spells")
    print(f"  {len(with_elem)} attack spells with element info")
    print(f"  {len(with_words)} attack spells with cast words")


if __name__ == "__main__":
    main()
