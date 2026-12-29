"""Turning a Weapon Proficiency reading into the perks the Build tab stores."""

from __future__ import annotations

import pytest

from tibiai.webui import main


@pytest.fixture
def resolve(monkeypatch):
    """Resolve one perk text read in tier 0 of a weapon listing three perks."""
    weapon = {"name": "Soultainter", "proficiency": [[{"text": t} for t in (
        "+5% critical extra damage for Death spells and runes",
        "+1.50% critical extra hit chance for Great Death Beam",
        "+4% damage against targets above 95% hit points")]]}
    monkeypatch.setattr(main, "_load_weapons", lambda: [weapon])
    monkeypatch.setattr(main, "_spell_names", lambda: ["Great Fire Wave", "Great Energy Beam"])
    main._perk_vocabulary.cache_clear()
    yield lambda text: main._resolve_proficiency(
        {"weapon": "soultainter", "perks": [{"column": 0, "text": text}]})["perk_matches"][0]
    main._perk_vocabulary.cache_clear()


@pytest.mark.parametrize(("read", "listed"), [
    ("5.00% critical extra damage for Death shells and runes",
     "+5% critical extra damage for Death spells and runes"),
    ("1.50% critical hit cham e for Great Death Beam",
     "+1.50% critical extra hit chance for Great Death Beam"),
    ("4.00% damage against targets ahave 95% hit points",
     "+4% damage against targets above 95% hit points"),
])
def test_a_listed_perk_takes_the_listed_wording(resolve, read, listed):
    match = resolve(read)
    assert (match["text"], match["swapped"]) == (listed, False)


@pytest.mark.parametrize(("read", "shown"), [
    # One number or one word away from a listed perk is still another perk.
    ("7.00% critical extra damage for Death shells and runes",
     "+7.00% critical extra damage for Death spells and runes"),
    ("5.00% critical extra damage for Great energy Beam",
     "+5.00% critical extra damage for Great Energy Beam"),
])
def test_a_swapped_perk_is_kept_as_read(resolve, read, shown):
    match = resolve(read)
    assert (match["text"], match["swapped"]) == (shown, True)
