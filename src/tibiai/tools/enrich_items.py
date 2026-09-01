#!/usr/bin/env python3
"""
Enrich items.json with objectclass (from tibiawiki.dev) and weapon proficiency
text (from the Fandom MediaWiki parse API).

Usage:
    python enrich_items.py                       # both phases
    python enrich_items.py --phase objectclass   # objectclass only
    python enrich_items.py --phase proficiency   # proficiency only
    python enrich_items.py --limit 10            # first N items (testing)
    python enrich_items.py --workers 20          # concurrency (default 20)
    python enrich_items.py --force               # re-fetch already-enriched items
"""

from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from tibiai.paths import ITEMS_JSON

ITEMS_PATH = ITEMS_JSON
TIBIAWIKI_ITEMS = "https://tibiawiki.dev/api/items"
FANDOM_PARSE    = "https://tibia.fandom.com/api.php"


# ── Phase 1: objectclass ──────────────────────────────────────────────────────

def fetch_objectclass(name: str) -> str | None:
    url_name = urllib.parse.quote(name.replace(" ", "_"), safe="")
    try:
        with urllib.request.urlopen(
            f"{TIBIAWIKI_ITEMS}/{url_name}", timeout=10
        ) as r:
            return json.loads(r.read()).get("objectclass")
    except Exception:
        return None


def run_objectclass(items: list[dict], workers: int, force: bool) -> None:
    todo = [
        item for item in items
        if force or "objectclass" not in item
    ]
    if not todo:
        print("objectclass: all items already enriched (use --force to re-fetch)")
        return

    print(f"objectclass: fetching for {len(todo)} items with {workers} workers…")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_objectclass, item["name"]): item for item in todo}
        for future in as_completed(futures):
            item = futures[future]
            item["objectclass"] = future.result()
            done += 1
            if done % 100 == 0 or done == len(todo):
                print(f"  {done}/{len(todo)}", flush=True)

    weapons = sum(1 for i in items if i.get("objectclass") == "Weapons")
    nulls   = sum(1 for i in items if i.get("objectclass") is None)
    print(f"objectclass done — {weapons} Weapons, {nulls} not found")


# ── Phase 2: proficiency ──────────────────────────────────────────────────────

def fetch_proficiency_html(name: str) -> str | None:
    params = urllib.parse.urlencode({
        "action": "parse",
        "page":   name.replace(" ", "_"),
        "prop":   "text",
        "format": "json",
        "disablelimitreport": "1",
    })
    req = urllib.request.Request(
        f"{FANDOM_PARSE}?{params}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read())
            return data.get("parse", {}).get("text", {}).get("*")
    except Exception:
        return None


def extract_proficiency(html: str) -> list[list[dict]] | None:
    from bs4 import BeautifulSoup  # available as transitive dep

    soup = BeautifulSoup(html, "html.parser")
    div  = soup.find(id="object-proficiency")
    if not div:
        return None
    table = div.find("table", class_="weapon_proficiency_table")
    if not table:
        return None
    tr = table.find("tr")
    if not tr:
        return None
    result = []
    for td in tr.find_all("td"):
        tier_perks: list[dict] = []
        icon_divs  = td.find_all("div", class_="weapon_proficiency_icon")
        text_divs  = td.select(".weapon_proficiency_text.weapon_proficiency_border")
        # Not strict: a malformed wiki row can list more icons than texts.
        for icon_div, text_div in zip(icon_divs, text_divs, strict=False):
            title = icon_div.get("title", "")
            # Main icon is in the div with class img32 or img38
            main_div = icon_div.find("div", class_=lambda c: c and ("img32" in c or "img38" in c))
            main_img = main_div.find("img").get("src", "") if main_div and main_div.find("img") else ""
            # Small perk-type icon comes from the Skillwheel sprite sheet
            small_img = ""
            for img in icon_div.find_all("img"):
                src = img.get("src", "")
                if "Skillwheel" in src:
                    small_img = src
                    break
            tier_perks.append({
                "text":      text_div.get_text(strip=True),
                "img":       main_img,
                "small_img": small_img,
                "title":     title,
            })
        result.append(tier_perks)
    return result if result else None


def fetch_and_extract(item: dict) -> list[list[dict]] | None:
    html = fetch_proficiency_html(item["name"])
    if html is None:
        return None
    return extract_proficiency(html)


def run_proficiency(items: list[dict], workers: int, force: bool) -> None:
    weapons = [
        item for item in items
        if item.get("objectclass") == "Weapons"
        and (force or "proficiency" not in item)
    ]
    if not weapons:
        print("proficiency: no weapons to enrich (run objectclass phase first, or use --force)")
        return

    print(f"proficiency: fetching for {len(weapons)} weapons with {workers} workers…")
    no_table: list[str] = []
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_and_extract, item): item for item in weapons}
        for future in as_completed(futures):
            item = futures[future]
            result = future.result()
            item["proficiency"] = result
            if result is None:
                no_table.append(item["name"])
            done += 1
            if done % 20 == 0 or done == len(weapons):
                print(f"  {done}/{len(weapons)}", flush=True)

    found = len(weapons) - len(no_table)
    print(f"proficiency done — {found} with table, {len(no_table)} without")
    if no_table:
        print("  No proficiency table:", ", ".join(no_table[:20]),
              "…" if len(no_table) > 20 else "")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--phase", choices=["objectclass", "proficiency"],
                    help="Run only this phase (default: both)")
    ap.add_argument("--limit", type=int, default=None,
                    help="Process only the first N items (for testing)")
    ap.add_argument("--workers", type=int, default=20,
                    help="Concurrent HTTP workers (default 20)")
    ap.add_argument("--force", action="store_true",
                    help="Re-fetch even if field already present")
    args = ap.parse_args()

    items: list[dict] = json.loads(ITEMS_PATH.read_text())
    if args.limit:
        items = items[: args.limit]

    run_oc   = args.phase in (None, "objectclass")
    run_prof = args.phase in (None, "proficiency")

    if run_oc:
        run_objectclass(items, args.workers, args.force)
        _save(items)

    if run_prof:
        # Use fewer workers for Fandom to avoid rate-limiting
        prof_workers = min(args.workers, 10)
        run_proficiency(items, prof_workers, args.force)
        _save(items)


def _save(items: list[dict]) -> None:
    # When testing with --limit, never overwrite the full file with a subset
    if len(items) < 6000:
        print(f"[dry-run] would save {len(items)} items (use without --limit to write)")
        return
    ITEMS_PATH.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n")
    print(f"Saved {len(items)} items → {ITEMS_PATH}")


if __name__ == "__main__":
    main()
