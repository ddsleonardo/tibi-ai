"""
One-time fetch of the TibiaWiki hunting-place list → hunting_places.json.

Run when you need to refresh the list. The output is committed to the repo so
the web UI's Hunt Planner preset picker doesn't depend on network access
(mirrors scripts/fetch_items.py and scripts/fetch_creatures.py).

Stores name + city per place; city is used as a dropdown subtitle.

Usage:
    python scripts/fetch_hunting_places.py
"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lib.fetch_wiki_api import clean_str, fetch_json  # noqa: E402

OUT = REPO_ROOT / "hunting_places.json"


def main() -> None:
    print("Fetching hunting places ...")
    data = fetch_json("huntingplaces?expand=true", timeout=90)
    print(f"  got {len(data)} hunting places")

    places = []
    for raw in data:
        if isinstance(raw, str):
            name, city = raw.strip(), None
        else:
            name, city = (raw.get("name") or "").strip(), clean_str(raw.get("city"))
        if name:
            places.append({"name": name, "city": city})

    places.sort(key=lambda p: p["name"].lower())
    OUT.write_text(json.dumps(places, indent=2, ensure_ascii=False))
    print(f"Wrote {len(places)} hunting places → {OUT}")


if __name__ == "__main__":
    main()
