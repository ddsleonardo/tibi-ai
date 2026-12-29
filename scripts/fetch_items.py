"""
Refresh data/items.json from TibiaWiki: add new items, update known ones.

Run after a game update, then `tibiai enrich-items --phase proficiency` for the
new weapons. The output is committed to the repo so the rest of the pipeline
doesn't depend on network access.

tibiawiki.dev lists the item names but refuses to expand that many pages, so
the infoboxes are read off the Fandom wiki, 50 pages per request. Fields this
script does not fetch (the weapon proficiencies) are kept.

    name         canonical (Title Case) name from the wiki
    plural       canonical plural (or null when the wiki has no plural set)
    article      "a" or "an" (lets the loot parser strip articles cleanly)
    objectclass  e.g. "Weapons"
    stackable    true / false, or null when unrecorded
    npcvalue     what an NPC pays, or null when unrecorded
    slot         where it is worn, e.g. "Head"; only on wearable items
    itemid       the client's ids for it, likewise

Items the wiki no longer lists are dropped, and printed.

Usage:
    uv run python scripts/fetch_items.py
"""

import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from tibiai.core.tibiawiki import clean_str, fetch_json
from tibiai.paths import ITEMS_JSON as OUT
from tibiai.tools.enrich_items import FANDOM_PARSE, _as_bool, _as_int

BATCH   = 50   # the most pages MediaWiki returns per request
WORKERS = 3    # a free service; be gentle

_FIELD_RE = re.compile(r"^\s*\|\s*(\w+)\s*=[^\S\n]*(.*?)\s*$", re.MULTILINE)


def parse_infobox(wikitext: str) -> dict | None:
    """Return the fields we keep from an item page, or None if it is not one."""
    raw = dict(_FIELD_RE.findall(wikitext))
    name = raw.get("name", "").strip()
    if not name or "{{Infobox" not in wikitext:
        return None
    slot = clean_str(raw.get("slot"))
    worn = {} if slot in (None, "--") else {
        "slot":   slot,
        "itemid": [int(i) for i in re.findall(r"\d+", raw.get("itemid", ""))],
    }
    return {
        "name":        name,
        "plural":      clean_str(raw.get("plural")),
        "article":     clean_str(raw.get("article")),
        "objectclass": clean_str(raw.get("objectclass")),
        "stackable":   _as_bool(raw.get("stackable")),
        "npcvalue":    _as_int(raw.get("npcvalue")),
        **worn,
    }


def fetch_pages(titles: list[str]) -> dict[str, str]:
    """Return {title: wikitext} for up to BATCH pages."""
    body = urllib.parse.urlencode({
        "action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
        "format": "json", "formatversion": "2", "titles": "|".join(titles),
    }).encode()
    req = urllib.request.Request(FANDOM_PARSE, data=body, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        pages = json.load(r)["query"]["pages"]
    return {p["title"]: p["revisions"][0]["slots"]["main"]["content"]
            for p in pages if p.get("revisions")}


def merge(known: list[dict], fetched: list[dict]) -> list[dict]:
    """Known items first and in their order, updated; then the new ones."""
    fresh  = {it["name"]: it for it in fetched}
    merged = [{**it, **fresh.pop(it["name"])} for it in known if it["name"] in fresh]
    return merged + sorted(fresh.values(), key=lambda it: it["name"].lower())


def main() -> None:
    titles = fetch_json("items")
    print(f"{len(titles)} items on the wiki, fetching ...")
    batches = [titles[i:i + BATCH] for i in range(0, len(titles), BATCH)]
    with ThreadPoolExecutor(WORKERS) as pool:
        pages = {t: text for got in pool.map(fetch_pages, batches) for t, text in got.items()}

    # A page that did not arrive would look like an item removed from the game.
    if missing := [t for t in titles if t not in pages]:
        raise SystemExit(f"{len(missing)} pages missing, nothing written: {missing[:10]}")

    known  = json.loads(OUT.read_text())
    merged = merge(known, [it for text in pages.values() if (it := parse_infobox(text))])

    before, after = {it["name"] for it in known}, {it["name"] for it in merged}
    print("Added:",   ", ".join(sorted(after - before)) or "none")
    print("Dropped:", ", ".join(sorted(before - after)) or "none")
    OUT.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    print(f"Wrote {len(merged)} items → {OUT}")


if __name__ == "__main__":
    main()
