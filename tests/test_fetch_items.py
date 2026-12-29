"""Refreshing data/items.json: reading an item page, and merging it in."""

from __future__ import annotations

import importlib.util

from tibiai.paths import REPO_ROOT

_spec = importlib.util.spec_from_file_location("fetch_items", REPO_ROOT / "scripts" / "fetch_items.py")
fetch_items = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_items)

PAGE = """{{Infobox Object|List={{{1|}}}|GetValue={{{GetValue|}}}
| name          = Greed Gland
| article       = a
| plural        = ?
| objectclass   = Plants, Animal Products, Food and Drink
| stackable     = Yes
| npcvalue      = 1,800
| notes         =
| history       =
}}"""


def test_an_item_page_is_read():
    assert fetch_items.parse_infobox(PAGE) == {
        "name": "Greed Gland", "plural": None, "article": "a",
        "objectclass": "Plants, Animal Products, Food and Drink",
        "stackable": True, "npcvalue": 1800,
    }


def test_only_a_wearable_item_gets_a_slot_and_ids():
    page = PAGE.replace("| notes ", "| slot = Head\n| itemid = 3387, 3388\n| notes ")
    item = fetch_items.parse_infobox(page)
    assert (item["slot"], item["itemid"]) == ("Head", [3387, 3388])


def test_an_empty_field_does_not_swallow_the_next_line():
    item = fetch_items.parse_infobox(PAGE.replace("= a\n", "=\n"))
    assert (item["article"], item["stackable"]) == (None, True)


def test_a_page_without_an_infobox_is_not_an_item():
    assert fetch_items.parse_infobox("#REDIRECT [[Greed Gland]]") is None


def test_merging_keeps_what_was_not_fetched():
    known = [{"name": "Axe", "npcvalue": 1, "proficiency": [["perk"]]}, {"name": "Test Axe"}]
    fetched = [{"name": "Zaoan Axe", "npcvalue": 9}, {"name": "Axe", "npcvalue": 7}]
    assert fetch_items.merge(known, fetched) == [
        {"name": "Axe", "npcvalue": 7, "proficiency": [["perk"]]},
        {"name": "Zaoan Axe", "npcvalue": 9},
    ]
