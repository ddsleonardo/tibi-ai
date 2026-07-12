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
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from lib.fetch_wiki_api import clean_str, fetch_json  # noqa: E402

OUT = REPO_ROOT / "items.json"


def main() -> None:
    print("Fetching items ...")
    data = fetch_json("items?expand=true")
    print(f"  got {len(data)} items")

    trimmed = []
    for it in data:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        trimmed.append({
            "name":    name,
            "plural":  clean_str(it.get("plural")),
            "article": clean_str(it.get("article")),
        })

    OUT.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False))
    print(f"Wrote {len(trimmed)} items → {OUT}")


if __name__ == "__main__":
    main()
