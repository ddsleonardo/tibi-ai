"""
One-time fetch of the TibiaWiki item table → /home/donleo/tibi-ai/items.json.

Run when you need to refresh the static item list. The output is committed to
the repo so the rest of the pipeline doesn't depend on network access.

Trimmed to the fields loot_summary.py actually needs:
    name      canonical (Title Case) name from the wiki
    plural    canonical plural (or null when the wiki has no plural set)
    article   "a" or "an" (lets the loot parser strip articles cleanly)

Usage:
    python scripts/fetch_items.py
"""

import json
import urllib.request
from pathlib import Path

URL = "https://tibiawiki.dev/api/items?expand=true"
OUT = Path(__file__).resolve().parent.parent / "items.json"


def main() -> None:
    print(f"Fetching {URL} ...")
    req = urllib.request.Request(URL, headers={"accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)

    print(f"  got {len(data)} items")

    trimmed = []
    for it in data:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        plural = it.get("plural")
        if plural in ("", "?"):
            plural = None
        article = it.get("article") or None
        trimmed.append({"name": name, "plural": plural, "article": article})

    OUT.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False))
    print(f"Wrote {len(trimmed)} items → {OUT}")


if __name__ == "__main__":
    main()
