"""
Fetch reference data from TibiaWiki API.

Usage:
    python -m tibiai.core.tibiawiki [--output data/spells.json]

Saves spells.json under data/. Re-run when the game updates.
The generated spells.json is consumed by other modules:

    import json
    from tibiai.paths import SPELLS_JSON
    with open(SPELLS_JSON) as f:
        SPELL_BY_WORDS = {s["words"]: s for s in json.load(f) if s.get("words")}

Creature resistances are fetched on demand via fetch_creature_resistance()
and cached by the caller.
"""

import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path

from tibiai.paths import SPELLS_JSON

# Single source of truth for the TibiaWiki API host. Every fetcher in the repo
# (lib + scripts/) goes through fetch_json() so the host and request headers
# live in one place.
API_BASE = "https://tibiawiki.dev/api/"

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


def fetch_json(path: str, timeout: int = 60):
    """GET https://tibiawiki.dev/api/<path> and return the parsed JSON.

    `path` is everything after the API base, e.g. "spells?expand=true" or
    "creatures/Dragon". Raises on network/HTTP errors (callers that want a
    soft failure wrap this in try/except).
    """
    req = urllib.request.Request(API_BASE + path, headers={"accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def clean_str(value) -> str | None:
    """Normalise a TibiaWiki string field: strip it, and map '' and '?' → None."""
    if not value:
        return None
    v = str(value).strip()
    return v if v and v != "?" else None


def _parse_mod(value: str) -> float | None:
    """Parse '70%' or '100%?' → 0.70. Returns None on failure."""
    if not value:
        return None
    v = str(value).strip().rstrip("?%")
    try:
        return float(v) / 100.0
    except ValueError:
        return None


# TibiaWiki 'status' values for spells that are not on the live game and should
# be dropped: 'deprecated' (removed from the game) and 'ts-only' (test server
# only). Compared case-insensitively — the wiki mixes 'deprecated'/'Deprecated'.
DROP_SPELL_STATUS = frozenset({"deprecated", "ts-only"})


def fetch_spells() -> list[dict]:
    """Fetch spell list from TibiaWiki and return normalised records.

    Deprecated and test-server-only spells are dropped, so live cast words map
    unambiguously (several deprecated spells reuse the words of a live spell).
    """
    raw = fetch_json("spells?expand=true")

    spells = []
    for entry in raw:
        status = (entry.get("status") or "").strip().lower()
        if status in DROP_SPELL_STATUS:
            continue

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
    try:
        data = fetch_json("creatures/" + urllib.parse.quote(name), timeout=timeout)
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
    parser.add_argument("--output", default=str(SPELLS_JSON),
                        help=f"Spell lookup output path (default: {SPELLS_JSON})")
    args = parser.parse_args()

    print(f"Fetching spells from {API_BASE}spells ...")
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
