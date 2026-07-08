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
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
URL = "https://tibiawiki.dev/api/huntingplaces?expand=true"
OUT = REPO_ROOT / "hunting_places.json"


def _clean(value) -> str | None:
    if not value:
        return None
    v = str(value).strip()
    return v if v and v != "?" else None


def main() -> None:
    print(f"Fetching {URL} ...")
    req = urllib.request.Request(URL, headers={"accept": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.load(resp)

    print(f"  got {len(data)} hunting places")

    places = []
    for raw in data:
        if isinstance(raw, str):
            name, city = raw.strip(), None
        else:
            name, city = (raw.get("name") or "").strip(), _clean(raw.get("city"))
        if name:
            places.append({"name": name, "city": city})

    places.sort(key=lambda p: p["name"].lower())
    OUT.write_text(json.dumps(places, indent=2, ensure_ascii=False))
    print(f"Wrote {len(places)} hunting places → {OUT}")


if __name__ == "__main__":
    main()
