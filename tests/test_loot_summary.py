"""Loot parsing: a comma-separated log line into per-drop rows."""

from __future__ import annotations

import pytest

from tibiai.pipeline import loot_summary as ls


@pytest.fixture
def index() -> dict[str, str]:
    """A miniature items index, shaped like the one built from data/items.json."""
    return {
        "gold coin": "gold coin",
        "platinum coin": "platinum coin",
        "platinum coins": "platinum coin",
        "dragon ham": "dragon ham",
    }


def test_article_and_count_forms(index):
    drops = ls._parse_loot_items("a gold coin, 3 platinum coins", index)
    assert [(d["item"], d["count"]) for d in drops] == [
        ("gold coin", 1),
        ("platinum coin", 3),
    ]


def test_empty_drop_is_recorded_as_nothing(index):
    """An empty drop still needs a row so kill counts stay right."""
    drops = ls._parse_loot_items("nothing", index)
    assert drops == [{"item": "nothing", "count": 0, "raw_item": "nothing"}]


def test_naive_depluralisation_covers_items_with_no_plural_field(index):
    assert ls._normalize_item("gold coins", index) == "gold coin"


def test_unknown_items_are_kept_raw_so_they_can_be_diagnosed(index):
    assert ls._normalize_item("an obscure widget", index) == "obscure widget"


def test_raw_text_is_preserved_alongside_the_parse(index):
    drops = ls._parse_loot_items("an obscure widget", index)
    assert drops[0]["raw_item"] == "an obscure widget"


def test_build_loot_table_numbers_each_creature_drop(index):
    entries = [
        {"frame": 10, "timestamp": "0.17", "game_time": "00:00:10",
         "creature": "dragon", "items": "a gold coin, 3 platinum coins"},
        {"frame": 20, "timestamp": "0.33", "game_time": "00:00:20",
         "creature": "dragon", "items": "nothing"},
    ]
    df = ls.build_loot_table(entries, index)
    assert df["loot_id"].tolist() == [0, 0, 1]
    assert df["loot_id"].nunique() == 2, "one loot_id per kill"


def test_build_loot_table_on_no_entries_keeps_its_columns():
    df = ls.build_loot_table([], {})
    assert df.empty
    assert "loot_id" in df.columns
