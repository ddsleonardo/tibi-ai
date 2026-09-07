#!/usr/bin/env python3
"""
Enrich items.json with per-item wiki fields (objectclass, stackable, npcvalue —
from tibiawiki.dev) and weapon proficiency text (from the Fandom MediaWiki
parse API).

Usage:
    tibiai enrich-items                       # both phases
    tibiai enrich-items --phase fields        # objectclass/stackable/npcvalue
    tibiai enrich-items --phase proficiency   # proficiency only
    tibiai enrich-items --limit 10            # first N items (testing)
    tibiai enrich-items --workers 20          # concurrency (default 20)
    tibiai enrich-items --force               # re-fetch already-enriched items
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from tibiai.paths import ITEMS_JSON

ITEMS_PATH = ITEMS_JSON
TIBIAWIKI_ITEMS = "https://tibiawiki.dev/api/items"
FANDOM_PARSE    = "https://tibia.fandom.com/api.php"


# ── Phase 1: per-item wiki fields ─────────────────────────────────────────────
# One request per item carries the whole infobox, so every field we want comes
# out of the same fetch. (`items?expand=true` would give the lot in one call,
# but the API answers that with 413 now — see scripts/fetch_items.py.)

# Field name on the wiki → key we store it under, with the parser for its value.
_ITEM_FIELDS = ("objectclass", "stackable", "npcvalue")

_RETRIES = 3
_BACKOFF = 1.0   # seconds before the first retry, doubling after that
_ABORT_AFTER = 100   # consecutive-from-the-start failures that mean "API is down"


def _as_bool(v) -> bool | None:
    """Wiki yes/no, in whatever case the page happens to use."""
    if v is None:
        return None
    s = str(v).strip().lower()
    return True if s == "yes" else False if s == "no" else None


def _as_int(v) -> int | None:
    """Wiki numbers, which sometimes carry thousands separators."""
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    try:
        return int(s)
    except ValueError:
        return None


def fetch_item_fields(name: str) -> tuple[dict | None, str | None]:
    """Return (fields, error) for one item.

    ``fields`` is None when the fetch failed, which means "ask again next run";
    a dict with None values means the wiki answered and simply records nothing.
    The error string is kept so a failed run can say *why* rather than just how
    many — a silent `except Exception` once turned an 87% failure rate into a
    run that looked like it had worked.

    Retries only what is worth retrying. A network-level error (timeout, reset)
    is transient and gets a widening pause; an HTTP status is the server's
    considered answer and is taken at face value. Retrying a 500 three times
    just triples the load on a backend that already said it is broken — an
    earlier run turned an outage into ~16,800 pointless requests that way.
    """
    url_name = urllib.parse.quote(name.replace(" ", "_"), safe="")
    url = f"{TIBIAWIKI_ITEMS}/{url_name}"
    last = "unknown"
    for attempt in range(_RETRIES):
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            return None, f"HTTP {e.code}"    # the server answered; believe it
        except Exception as e:               # noqa: BLE001 — reported, not swallowed
            last = type(e).__name__
        else:
            return {
                "objectclass": data.get("objectclass"),
                "stackable":   _as_bool(data.get("stackable")),
                "npcvalue":    _as_int(data.get("npcvalue")),
            }, None
        if attempt < _RETRIES - 1:
            time.sleep(_BACKOFF * (2 ** attempt))
    return None, last


def run_fields(items: list[dict], workers: int, force: bool) -> None:
    todo = [
        item for item in items
        if force or any(f not in item for f in _ITEM_FIELDS)
    ]
    if not todo:
        print("fields: all items already enriched (use --force to re-fetch)")
        return

    print(f"fields: fetching {', '.join(_ITEM_FIELDS)} for {len(todo)} items "
          f"with {workers} workers…")
    done = ok = 0
    aborted = False
    errors: Counter[str] = Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_item_fields, item["name"]): item for item in todo}
        for future in as_completed(futures):
            item = futures[future]
            fields, err = future.result()
            if fields is None:
                # Leave the keys absent so the next run retries this item
                # rather than caching a fetch failure as "the wiki has none".
                errors[err or "unknown"] += 1
            else:
                item.update(fields)
                ok += 1
            done += 1
            # Circuit breaker: if the first _ABORT_AFTER results all failed, the
            # API is down rather than these items being odd. Stop instead of
            # working through thousands more requests to learn the same thing.
            if ok == 0 and done >= _ABORT_AFTER:
                aborted = True
                for f in futures:
                    f.cancel()
                break
            if done % 500 == 0 or done == len(todo):
                print(f"  {done}/{len(todo)}", flush=True)

    weapons   = sum(1 for i in items if i.get("objectclass") == "Weapons")
    stackable = sum(1 for i in items if i.get("stackable") is True)
    valued    = sum(1 for i in items if (i.get("npcvalue") or 0) > 0)
    missing   = sum(1 for i in items if "npcvalue" not in i)
    failed    = sum(errors.values())
    print(f"fields done — {weapons} Weapons, {stackable} stackable, "
          f"{valued} with an npcvalue > 0")
    if aborted:
        why = ", ".join(f"{n}x {e}" for e, n in errors.most_common())
        print(f"  ABORTED — first {done} fetches all failed ({why}).")
        print("  tibiawiki.dev looks down; nothing was learned, so nothing was "
              "written for those items. Re-run when it answers again.")
    elif failed:
        why = ", ".join(f"{n}x {e}" for e, n in errors.most_common())
        print(f"  {failed} fetches FAILED ({why})")
        print(f"  {missing} items still have no fields — re-run to pick them up")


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
    # "objectclass" kept as an alias: the phase grew to fetch more than that,
    # but the old name is in docs/USAGE.md and in muscle memory.
    ap.add_argument("--phase", choices=["fields", "objectclass", "proficiency"],
                    help="Run only this phase (default: both)")
    ap.add_argument("--limit", type=int, default=None,
                    help="Process only the first N items (for testing)")
    ap.add_argument("--workers", type=int, default=8,
                    help="Concurrent HTTP workers (default 8; tibiawiki.dev is "
                         "a free service and starts erroring under a burst)")
    ap.add_argument("--force", action="store_true",
                    help="Re-fetch even if field already present")
    args = ap.parse_args()

    items: list[dict] = json.loads(ITEMS_PATH.read_text())
    if args.limit:
        items = items[: args.limit]

    run_fld  = args.phase in (None, "fields", "objectclass")
    run_prof = args.phase in (None, "proficiency")

    if run_fld:
        run_fields(items, args.workers, args.force)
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
