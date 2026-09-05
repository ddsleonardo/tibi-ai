"""The per-creature loot summary the battle report shows."""

from __future__ import annotations

import pandas as pd
import pytest

from tibiai.core import db
from tibiai.webui import report


@pytest.fixture
def loot_db(tmp_path, monkeypatch):
    """Point db.connect() at a throwaway file and ingest rows into it."""
    path = tmp_path / "tibiai.db"
    monkeypatch.setattr(db, "DB_PATH", path)

    def _ingest(rows: list[dict], stem: str = "hunt") -> dict:
        df = pd.DataFrame([{
            "loot_id": r["kill"], "frame": 100 + r["kill"], "timestamp": "0.00",
            "game_time": "00:01:00", "creature": r["creature"], "item": r["item"],
            "count": r["count"], "raw_item": f"{r['count']} {r['item']}",
        } for r in rows])
        db.ingest_loot(stem, df, db_path=path)
        return report.build_loot_summary(stem)

    return _ingest


def drop(kill, creature, item, count):
    return {"kill": kill, "creature": creature, "item": item, "count": count}


def _item(result, creature, item):
    row = next(r for r in result["rows"] if r["creature"] == creature)
    return next(i for i in row["items"] if i["item"] == item)


def test_split_stack_counts_once(loot_db):
    """Tibia writes a big stack as several entries of one loot message."""
    result = loot_db([
        drop(0, "Weeper", "gold coin", 100),
        drop(0, "Weeper", "gold coin", 11),
    ])
    gold = _item(result, "Weeper", "gold coin")
    assert gold["drops"] == 1              # one kill dropped gold, not two
    assert gold["total"] == 111
    assert gold["avg_per_drop"] == 111.0


def test_the_two_averages_differ_when_an_item_skips_kills(loot_db):
    """Two kills, one dropping 4 mushrooms: 4 per drop but 2 per kill."""
    result = loot_db([
        drop(0, "Weeper", "gold coin", 50),
        drop(0, "Weeper", "brown mushroom", 4),
        drop(1, "Weeper", "gold coin", 50),
    ])
    shroom = _item(result, "Weeper", "brown mushroom")
    assert shroom["drops"] == 1
    assert shroom["drop_rate"] == 0.5
    assert shroom["avg_per_drop"] == 4.0
    assert shroom["avg_per_kill"] == 2.0


def test_coins_carry_a_range(loot_db):
    result = loot_db([
        drop(0, "Weeper", "gold coin", 10),
        drop(1, "Weeper", "gold coin", 90),
        drop(2, "Weeper", "crystal coin", 3),
        drop(2, "Weeper", "platinum coin", 7),
    ])
    gold = _item(result, "Weeper", "gold coin")
    assert (gold["min"], gold["max"]) == (10, 90)
    for coin in ("gold coin", "crystal coin", "platinum coin"):
        assert _item(result, "Weeper", coin)["is_coin"]


def test_a_stackable_non_coin_carries_a_range_too(loot_db):
    """Anything that ever drops in multiples has a range worth showing."""
    result = loot_db([
        drop(0, "Weeper", "crystalline arrow", 5),
        drop(1, "Weeper", "crystalline arrow", 12),
    ])
    arrow = _item(result, "Weeper", "crystalline arrow")
    assert not arrow["is_coin"]
    assert (arrow["min"], arrow["max"]) == (5, 12)


def test_an_item_that_only_ever_drops_one_has_no_range(loot_db):
    """min = max = 1 is noise, so the cells stay empty."""
    result = loot_db([
        drop(0, "Weeper", "great health potion", 1),
        drop(1, "Weeper", "great health potion", 1),
    ])
    potion = _item(result, "Weeper", "great health potion")
    assert potion["avg_per_drop"] == 1.0
    assert potion["min"] is None and potion["max"] is None
    assert not potion["is_coin"]


def test_one_multiple_is_enough_to_earn_a_range(loot_db):
    """Two singles and a double still vary, so the range is shown."""
    result = loot_db([
        drop(0, "Weeper", "iron ore", 1),
        drop(1, "Weeper", "iron ore", 1),
        drop(2, "Weeper", "iron ore", 2),
    ])
    ore = _item(result, "Weeper", "iron ore")
    assert ore["avg_per_drop"] != 1.0
    assert (ore["min"], ore["max"]) == (1, 2)


def test_a_coin_keeps_its_range_even_dropping_singles(loot_db):
    """Coins are ranged on principle, not on whether this hunt varied."""
    result = loot_db([drop(0, "Weeper", "platinum coin", 1)])
    coin = _item(result, "Weeper", "platinum coin")
    assert (coin["min"], coin["max"]) == (1, 1)


def test_a_split_coin_stack_ranges_over_kill_totals(loot_db):
    """The range is over what a kill yielded, not over the log's entries."""
    result = loot_db([
        drop(0, "Weeper", "gold coin", 100),
        drop(0, "Weeper", "gold coin", 11),   # same kill → 111
        drop(1, "Weeper", "gold coin", 40),
    ])
    gold = _item(result, "Weeper", "gold coin")
    assert (gold["min"], gold["max"]) == (40, 111)


def test_items_are_ordered_by_how_reliably_they_drop(loot_db):
    result = loot_db([
        drop(0, "Weeper", "gold coin", 50), drop(0, "Weeper", "rare tooth", 1),
        drop(1, "Weeper", "gold coin", 50),
        drop(2, "Weeper", "gold coin", 50),
    ])
    assert [i["item"] for i in result["rows"][0]["items"]] == ["gold coin", "rare tooth"]


def test_creatures_are_ordered_by_kills(loot_db):
    result = loot_db([
        drop(0, "Weeper", "gold coin", 1),
        drop(1, "Lava Golem", "gold coin", 1),
        drop(2, "Lava Golem", "gold coin", 1),
    ])
    assert [r["creature"] for r in result["rows"]] == ["Lava Golem", "Weeper"]
    assert [r["kills"] for r in result["rows"]] == [2, 1]
    assert result["kills"] == 3


def test_kills_count_the_creature_not_its_item_rows(loot_db):
    result = loot_db([
        drop(0, "Weeper", "gold coin", 1),
        drop(0, "Weeper", "platinum coin", 1),
        drop(0, "Weeper", "iron ore", 1),
    ])
    assert result["rows"][0]["kills"] == 1


def test_a_video_with_no_loot_is_reported_as_such(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")
    result = report.build_loot_summary("never_ingested")
    assert result["ready"] is False
    assert result["rows"] == []
