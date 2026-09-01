"""The damage table builder and its parsing helpers."""

from __future__ import annotations

from tibiai.pipeline import damage_summary as ds


def hit(frame, creature, amount, **extra):
    """One classified damage line, shaped the way postprocess writes them."""
    return {
        "type": "damage_dealt", "frame": frame, "timestamp": f"{frame / 60:.2f}",
        "game_time": "00:01:00", "creature": creature, "amount": amount,
        "critical": False, **extra,
    }


def test_same_frame_hits_share_one_damage_id():
    """Hits landing on one frame came from one area spell, so they group."""
    df = ds.build_damage_table([
        hit(100, "Iks Yapunac", 400),
        hit(100, "Mitmah Scout", 380),
        hit(140, "Mitmah Scout", 420),
    ])
    assert df["damage_id"].tolist() == [1, 1, 2]


def test_negligible_hits_are_dropped():
    df = ds.build_damage_table([hit(100, "Iks Yapunac", 400), hit(120, "Iks Yapunac", 3)])
    assert df["amount"].tolist() == [400]


def test_min_damage_is_configurable():
    entries = [hit(100, "Iks Yapunac", 400), hit(120, "Iks Yapunac", 3)]
    assert len(ds.build_damage_table(entries, min_damage=0)) == 2


def test_reflection_keeps_its_own_source_and_survives_the_cut():
    """Reflection procs are small by nature; the min-damage cut would erase
    the whole mechanic, so they are exempt and tagged as their own source."""
    df = ds.build_damage_table([hit(100, "Iks Yapunac", 32, bonus="(damage reflection)")])
    assert df["source"].tolist() == [ds.REFLECT_SOURCE]


def test_experience_line_marks_the_previous_hit_as_a_kill():
    df = ds.build_damage_table([
        hit(100, "Iks Yapunac", 400),
        {"type": "experience_gained", "frame": 100, "timestamp": "1.67",
         "game_time": "00:01:00", "amount": 900},
    ])
    assert df["kill"].tolist() == [True]


def test_rune_use_is_attributed_to_the_damage_it_causes():
    df = ds.build_damage_table([
        {"type": "item_use", "frame": 100, "timestamp": "1.67",
         "game_time": "00:01:00", "item": "avalanche rune"},
        hit(104, "Iks Yapunac", 400),
    ])
    assert df["source"].tolist() == ["avalanche"]


def test_rune_attribution_expires_after_its_window():
    df = ds.build_damage_table([
        {"type": "item_use", "frame": 100, "timestamp": "1.67",
         "game_time": "00:01:00", "item": "avalanche rune"},
        hit(100 + ds.RUNE_ATTRIBUTION_FRAMES + 10, "Iks Yapunac", 400),
    ])
    assert df["source"].isna().all()


def test_empty_input_yields_an_empty_table_not_an_error():
    df = ds.build_damage_table([])
    assert df.empty
    assert "damage_id" in df.columns


def test_healing_table_excludes_summons():
    entries = [
        {"type": "creature_heal", "frame": 10, "timestamp": "0.17",
         "game_time": "00:00:10", "creature": "Betrayed Wraith", "amount": 537},
        {"type": "creature_heal", "frame": 20, "timestamp": "0.33",
         "game_time": "00:00:20", "creature": "Skeleton", "amount": 40},
    ]
    df = ds.build_healing_table(entries, exclude=["skeleton"])
    assert df["creature"].tolist() == ["Betrayed Wraith"]


def test_mana_buffer_is_not_counted_as_a_drain():
    """Mana Buffer soaks damage into the mana pool — same log line, but orders
    of magnitude larger, so it would swamp any drain distribution."""
    entries = [
        {"type": "mana_drain", "frame": 10, "timestamp": "0.17", "game_time": "00:00:10",
         "creature": "lost berserker", "amount": 67, "bonus": None},
        {"type": "mana_drain", "frame": 20, "timestamp": "0.33", "game_time": "00:00:20",
         "creature": "lost berserker", "amount": 3100, "bonus": "(mana buffer)"},
    ]
    df = ds.build_mana_drain_table(entries)
    assert df["amount"].tolist() == [67]


def test_parse_element_bonuses():
    assert ds._parse_element_bonuses("F:12 I:8") == {"fire": 12.0, "ice": 8.0}


def test_parse_element_bonuses_skips_unparseable_values():
    assert ds._parse_element_bonuses("F:12 I:oops") == {"fire": 12.0}


def test_parse_spell_bonuses_keeps_multi_word_spell_names():
    """Entries are double-space separated so spell words can contain spaces."""
    assert ds._parse_spell_bonuses("exevo gran mas vis:10  exori vis:5") == {
        "exevo gran mas vis": 10.0,
        "exori vis": 5.0,
    }
