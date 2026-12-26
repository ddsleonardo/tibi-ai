"""
One-time fetch of the TibiaWiki creature table → data/creatures.json.

Run when you need to refresh the static creature list. The output is committed
to the repo so the web UI's Hunt Planner doesn't depend on network access at
request time (mirrors scripts/fetch_items.py).

Reuses the element-field mapping and modifier parser from tibiai.core.tibiawiki
so there is a single source of truth for how TibiaWiki damage modifiers are read.

Elemental modifiers are stored as percentages (100 = neutral, >100 = weakness,
<100 = resistance, 0 = immune, null = unknown) to match the Hunt Planner UI.

Sprite URLs are looked up on the Fandom wiki, 50 creatures per request. For a
creature it has no picture of, the URL is guessed from the name instead
(https://static.tibia.com/images/library/<slug>.gif), which only sometimes exists.

Usage:
    uv run python scripts/fetch_creatures.py
"""

import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from tibiai.core.tibiawiki import ELEMENT_FIELD, _parse_mod, fetch_json
from tibiai.paths import CREATURES_JSON as OUT
from tibiai.tools.enrich_items import FANDOM_PARSE

BATCH   = 50   # the most pages MediaWiki returns per request
WORKERS = 3    # a free service; be gentle


def parse_images(query: dict) -> dict[str, str]:
    """Return {creature name: sprite URL} from an imageinfo reply."""
    asked = {n["to"]: n["from"] for n in query.get("normalized", [])}
    return {
        asked.get(p["title"], p["title"]).removeprefix("File:").removesuffix(".gif"):
            p["imageinfo"][0]["url"]
        for p in query["pages"] if p.get("imageinfo")
    }


def fetch_images(names: list[str]) -> dict[str, str]:
    """Look up the sprites of up to BATCH creatures."""
    body = urllib.parse.urlencode({
        "action": "query", "prop": "imageinfo", "iiprop": "url",
        "format": "json", "formatversion": "2",
        "titles": "|".join(f"File:{n}.gif" for n in names),
    }).encode()
    req = urllib.request.Request(FANDOM_PARSE, data=body, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return parse_images(json.load(r)["query"])


def _guess_image_url(name: str) -> str:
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

    names = [n for raw in data if (n := (raw.get("name") or "").strip())]
    images: dict[str, str] = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        for found in pool.map(fetch_images, [names[i:i + BATCH] for i in range(0, len(names), BATCH)]):
            images |= found
    print(f"  got {len(images)} sprites")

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
            "image_url":      images.get(name) or _guess_image_url(name),
        }
        for elem, field in ELEMENT_FIELD.items():
            record[f"mod_{elem}"] = _mod_percent(raw, field)
        trimmed.append(record)

    trimmed.sort(key=lambda c: c["name"].lower())
    OUT.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False))
    print(f"Wrote {len(trimmed)} creatures → {OUT}")


if __name__ == "__main__":
    main()
