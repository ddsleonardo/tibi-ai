"""
One-time fetch of the TibiaWiki creature table → /home/donleo/tibi-ai/creatures.json.

Run when you need to refresh the static creature list. The output is committed
to the repo so the web UI's Hunt Planner doesn't depend on network access at
request time (mirrors scripts/fetch_items.py).

Reuses the element-field mapping and modifier parser from lib/fetch_wiki_api.py
so there is a single source of truth for how TibiaWiki damage modifiers are read.

Elemental modifiers are stored as percentages (100 = neutral, >100 = weakness,
<100 = resistance, 0 = immune, null = unknown) to match the Hunt Planner UI.

Creature sprite URLs are derived from the canonical name
(https://static.tibia.com/images/library/<slug>.gif) rather than fetched
per-creature, so this stays a single bulk request.

Usage:
    python scripts/fetch_creatures.py
"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lib.fetch_wiki_api import ELEMENT_FIELD, _parse_mod, fetch_json  # noqa: E402

OUT = REPO_ROOT / "creatures.json"


def _image_url(name: str) -> str:
    """Derive the static.tibia.com sprite URL from a creature name."""
    slug = name.lower().replace(" ", "").replace("'", "")
    return f"https://static.tibia.com/images/library/{slug}.gif"


def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _str_or_none(value) -> str | None:
    """TibiaWiki string field → cleaned string, or None for blanks/placeholders."""
    text = (value or "").strip()
    return text if text and text not in ("--", "?") else None


def _mod_percent(raw: dict, field: str) -> float | None:
    """TibiaWiki modifier → percentage number (100 = neutral), or None."""
    frac = _parse_mod(raw.get(field, ""))
    return None if frac is None else round(frac * 100, 1)


def main() -> None:
    print("Fetching creatures ...")
    data = fetch_json("creatures?expand=true")
    print(f"  got {len(data)} creatures")

    trimmed = []
    for raw in data:
        name = (raw.get("name") or "").strip()
        if not name:
            continue
        record = {
            "name":           name,
            "hp":             _int_or_none(raw.get("hp")),
            "exp":            _int_or_none(raw.get("exp")),
            "bestiary_class": _str_or_none(raw.get("bestiaryclass")),
            "image_url":      _image_url(name),
        }
        for elem, field in ELEMENT_FIELD.items():
            record[f"mod_{elem}"] = _mod_percent(raw, field)
        trimmed.append(record)

    trimmed.sort(key=lambda c: c["name"].lower())
    OUT.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False))
    print(f"Wrote {len(trimmed)} creatures → {OUT}")


if __name__ == "__main__":
    main()
