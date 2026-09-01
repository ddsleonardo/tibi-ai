"""Message classification: real log lines in, typed fields out."""

from __future__ import annotations

import pytest

from tibiai.core.templates import match_line


def test_damage_dealt():
    r = match_line("00:31:07 A demon outcast loses 428 hitpoints due to your attack.")
    assert r["type"] == "damage_dealt"
    assert r["game_time"] == "00:31:07"
    assert r["creature"] == "demon outcast"
    assert r["amount"] == 428
    assert r["amount"] != "428", "numeric slots must come back as ints"
    assert r["critical"] is False


def test_critical_hit_is_flagged():
    """The game words a crit differently ("your critical attack"), and that
    wording — not the bonus suffix — is what sets the flag."""
    r = match_line("00:31:08 A demon outcast loses 1204 hitpoints due to your critical attack.")
    assert r["type"] == "damage_dealt"
    assert r["critical"] is True
    assert match_line(
        "00:31:08 A demon outcast loses 1204 hitpoints due to your attack."
    )["critical"] is False


def test_bonus_suffix_is_split_off_the_body():
    r = match_line(
        "00:31:09 A lost berserker loses 611 hitpoints due to your attack. "
        "(active prey bonus)"
    )
    assert r["amount"] == 611
    assert r["bonus"] == "(active prey bonus)"


def test_mana_drain():
    r = match_line("00:12:44 You lose 67 mana due to an attack by a lost berserker.")
    assert r["amount"] == 67
    assert r["creature"] == "lost berserker"


def test_creature_self_heal():
    r = match_line("00:22:01 A betrayed wraith healed itself for 537 hitpoints.")
    assert r["creature"] == "betrayed wraith"
    assert r["amount"] == 537


def test_loot_line_keeps_the_item_list():
    r = match_line("00:04:19 Loot of a dragon: a gold coin, 3 platinum coins.")
    assert r["type"] == "loot"
    assert r["creature"] == "dragon"
    assert "platinum coins" in r["items"]


@pytest.mark.parametrize("line", [
    "00:31:07 A demon outcast Ioses 428 hitpoints due to your attack.",   # l read as I
    "00:31:07 A demon outcast loses 428 hitpoints due to your attaek.",   # c read as e
    "00:31:07 A demon outcast loses 428 hitpoints due to your attack,",   # . read as ,
])
def test_ocr_typos_still_match(line):
    """One wrong character per word must not lose the line — the normaliser
    snaps each token to the closest keyword within edit distance 1."""
    r = match_line(line)
    assert r is not None and r["amount"] == 428


def test_line_without_a_timestamp_is_rejected():
    assert match_line("A demon outcast loses 428 hitpoints due to your attack.") is None


def test_unknown_message_is_rejected():
    assert match_line("00:31:07 Something entirely unlike a combat message.") is None


def test_missing_final_period_is_tolerated():
    """OCR drops the trailing period often enough to matter."""
    assert match_line("00:12:44 You lose 67 mana due to an attack by a lost berserker")
