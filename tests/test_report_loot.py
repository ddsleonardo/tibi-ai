"""The per-creature loot summary the battle report shows."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from tibiai.core import db
from tibiai.webui import report


@pytest.fixture
def loot_db(tmp_path, monkeypatch):
    """Throwaway DB and items.json, so neither the live data nor the wiki matter.

    `items` shapes the reference data the report reads: each entry is
    (name, stackable, npcvalue). An item left out of it is one items.json does
    not know — an OCR misread, say.
    """
    path = tmp_path / "tibiai.db"
    items_path = tmp_path / "items.json"
    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(report, "ITEMS_JSON", items_path)
    items_path.write_text("[]")

    def _ingest(rows: list[dict], items: list[tuple] | None = None,
                stem: str = "hunt") -> dict:
        items_path.write_text(json.dumps([
            {"name": n, "stackable": st, "npcvalue": v} for n, st, v in (items or [])
        ]))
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


def test_stackable_items_carry_a_range(loot_db):
    result = loot_db(
        [drop(0, "Weeper", "gold coin", 10), drop(1, "Weeper", "gold coin", 90)],
        items=[("gold coin", True, 1)],
    )
    gold = _item(result, "Weeper", "gold coin")
    assert (gold["min"], gold["max"]) == (10, 90)
    assert gold["stackable"] and gold["is_coin"]


def test_a_stackable_non_coin_carries_a_range_too(loot_db):
    """Stackability is what earns the range, not being currency."""
    result = loot_db(
        [drop(0, "Weeper", "crystalline arrow", 5),
         drop(1, "Weeper", "crystalline arrow", 12)],
        items=[("crystalline arrow", True, 4)],
    )
    arrow = _item(result, "Weeper", "crystalline arrow")
    assert not arrow["is_coin"]
    assert (arrow["min"], arrow["max"]) == (5, 12)


def test_a_stackable_that_only_dropped_singles_still_shows_its_range(loot_db):
    """The rule is stackability, not whether this hunt happened to vary."""
    result = loot_db(
        [drop(0, "Weeper", "onyx chip", 1)],
        items=[("onyx chip", True, 500)],
    )
    assert (_item(result, "Weeper", "onyx chip")["min"],
            _item(result, "Weeper", "onyx chip")["max"]) == (1, 1)


def test_non_stackable_items_have_no_range(loot_db):
    result = loot_db(
        [drop(0, "Weeper", "magma legs", 1)],
        items=[("magma legs", False, 11000)],
    )
    legs = _item(result, "Weeper", "magma legs")
    assert legs["min"] is None and legs["max"] is None
    assert not legs["stackable"]


def test_an_item_the_wiki_does_not_know_gets_no_range(loot_db):
    """An OCR misread is absent from items.json, so nothing is claimed of it."""
    result = loot_db([drop(0, "Weeper", "blazing none", 3)])
    junk = _item(result, "Weeper", "blazing none")
    assert junk["min"] is None and junk["max"] is None
    assert junk["npcvalue"] is None and junk["value_total"] == 0


# ---------------------------------------------------------------------------
# Value per kill
# ---------------------------------------------------------------------------

def test_value_per_kill_prices_loot_at_npc_rates(loot_db):
    """2 kills: 100 + 40 platinum at 100gp, plus one 11,000gp pair of legs."""
    result = loot_db(
        [drop(0, "Weeper", "platinum coin", 100),
         drop(0, "Weeper", "magma legs", 1),
         drop(1, "Weeper", "platinum coin", 40)],
        items=[("platinum coin", True, 100), ("magma legs", False, 11000)],
    )
    row = result["rows"][0]
    assert _item(result, "Weeper", "platinum coin")["value_total"] == 14_000
    assert _item(result, "Weeper", "magma legs")["value_total"] == 11_000
    assert row["value_total"] == 25_000
    assert row["value_per_kill"] == 12_500.0
    assert row["unpriced"] == 0


def test_unpriced_items_count_as_zero_and_are_tallied(loot_db):
    result = loot_db(
        [drop(0, "Weeper", "platinum coin", 10),
         drop(0, "Weeper", "demonic matter", 2)],
        items=[("platinum coin", True, 100), ("demonic matter", True, 0)],
    )
    row = result["rows"][0]
    assert _item(result, "Weeper", "demonic matter")["value_total"] == 0
    assert row["value_total"] == 1_000
    assert row["unpriced"] == 1


def test_value_per_kill_is_zero_when_nothing_is_priced(loot_db):
    result = loot_db([drop(0, "Weeper", "mystery blob", 5)])
    row = result["rows"][0]
    assert row["value_total"] == 0
    assert row["value_per_kill"] == 0.0
    assert row["unpriced"] == 1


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
