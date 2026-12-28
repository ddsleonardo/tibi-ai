"""The damage table builder and its parsing helpers."""

from __future__ import annotations

import json

import pandas as pd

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


def test_only_the_creature_resistance_is_taken_out_of_a_hit():
    """Spells lose the resistance, crit or not; weapon hits have no known element."""
    df = pd.DataFrame({
        "creature": "Rhindeer", "amount": [200, 300, 100, 200],
        "source": ["exori gran vis", "exori gran vis", None, "exori gran vis"],
        "critical": [False, True, False, False], "kill": [False, False, False, True],
        "charms": None,
    })
    out = ds._add_elem_corrected_damage(
        df, {"Rhindeer": {"energy": 0.5, "physical": 0.5}},
        [{"words": "exori gran vis", "element": "Energy"}],
    )
    assert out["amount_elem_corrected"].fillna(-1).tolist() == [400, 600, -1, -1]


# ---------------------------------------------------------------------------
# Death Echo's delayed second strike
# ---------------------------------------------------------------------------

def echo_row(frame, secs, creature, amount, *, player="you", source=None,
             damage_id=1, critical=False):
    """One row shaped the way build_damage_table leaves them for echo tagging."""
    return {
        "player": player, "frame": frame, "timestamp": f"{secs:.2f}",
        "source": source, "creature": creature, "amount": amount,
        "critical": critical, "damage_id": damage_id,
    }


def echo_df(rows):
    return pd.DataFrame(rows)


def cast(frame, secs, damage_id=1, **kw):
    """The impact frame of a Death Echo cast: already attributed to the spell."""
    return echo_row(frame, secs, source=ds.ECHO_SPELL, damage_id=damage_id, **kw)


def test_echo_second_strike_inherits_the_cast_source_and_id():
    """A half-strength repeat ~1s later is the same attack, so it joins its id."""
    df = ds._assign_echo_second_hits(echo_df([
        cast(100, 10.00, creature="Iks Yapunac",  amount=400),
        cast(100, 10.00, creature="Mitmah Scout", amount=380),
        echo_row(160, 11.00, "Iks Yapunac",  200, damage_id=2),
        echo_row(160, 11.00, "Mitmah Scout", 190, damage_id=2),
    ]))
    second = df[df["frame"] == 160]
    assert second["is_echo"].all()
    assert (second["source"] == ds.ECHO_SPELL).all()
    assert (second["damage_id"] == 1).all()          # folded into the cast
    assert not df[df["frame"] == 100]["is_echo"].any()


def test_echo_leaves_hits_that_are_too_strong_to_be_a_repeat():
    """75% of the first strike is a separate attack, not the echo."""
    df = ds._assign_echo_second_hits(echo_df([
        cast(100, 10.00, creature="Iks Yapunac", amount=400),
        echo_row(160, 11.00, "Iks Yapunac", 300, damage_id=2),
    ]))
    assert not df["is_echo"].any()
    assert df.loc[df["frame"] == 160, "source"].isna().all()


def test_echo_ignores_frames_outside_the_delay_window():
    df = ds._assign_echo_second_hits(echo_df([
        cast(100, 10.00, creature="Iks Yapunac", amount=400),
        echo_row(130, 10.40, "Iks Yapunac", 200, damage_id=2),   # too soon
        echo_row(280, 13.00, "Iks Yapunac", 200, damage_id=3),   # too late
    ]))
    assert not df["is_echo"].any()


def test_echo_will_not_claim_a_frame_that_already_has_a_source():
    """A frame carrying an attributed hit belongs to a cast of its own."""
    df = ds._assign_echo_second_hits(echo_df([
        cast(100, 10.00, creature="Iks Yapunac", amount=400),
        echo_row(160, 11.00, "Iks Yapunac",  200, source="exori", damage_id=2),
        echo_row(160, 11.00, "Mitmah Scout", 190, damage_id=2),
    ]))
    assert not df["is_echo"].any()


def test_two_casts_cannot_claim_the_same_echo_frame():
    df = ds._assign_echo_second_hits(echo_df([
        cast(100, 10.00, creature="Iks Yapunac", amount=400, damage_id=1),
        cast(105, 10.05, creature="Iks Yapunac", amount=360, damage_id=2),
        echo_row(160, 11.00, "Iks Yapunac", 200, damage_id=3),
    ]))
    claimed = df[df["is_echo"]]
    assert len(claimed) == 1
    assert claimed["damage_id"].nunique() == 1


def test_echo_does_not_cross_players():
    """One player's cast cannot claim another player's unattributed frame."""
    df = ds._assign_echo_second_hits(echo_df([
        cast(100, 10.00, creature="Iks Yapunac", amount=400, player="you"),
        echo_row(160, 11.00, "Iks Yapunac", 200, player="Someone", damage_id=2),
    ]))
    assert not df["is_echo"].any()


def test_a_log_without_death_echo_is_untouched_but_flagged():
    df = ds._assign_echo_second_hits(echo_df([
        echo_row(100, 10.00, "Iks Yapunac", 400, source="exori gran"),
        echo_row(160, 11.00, "Iks Yapunac", 200),
    ]))
    assert df["is_echo"].tolist() == [False, False]
    assert df.loc[df["frame"] == 160, "source"].isna().all()


# ---------------------------------------------------------------------------
# Frame skips
# ---------------------------------------------------------------------------

def _crops_manifest(tmp_path, entries, region="server_log"):
    d = tmp_path / f"_crops_{region}"
    d.mkdir(parents=True)
    (d / "_manifest.json").write_text(json.dumps(entries))
    return tmp_path


def test_full_scrolls_are_read_from_the_crops_manifest(tmp_path):
    out = _crops_manifest(tmp_path, [
        {"frame_number": 0,   "n_new_lines": None},   # start of hunt, not a skip
        {"frame_number": 100, "n_new_lines": 2},
        {"frame_number": 250, "n_new_lines": None},
        {"frame_number": 400, "n_new_lines": 1},
        {"frame_number": 900, "n_new_lines": None},
    ])
    assert ds.load_skipped_frames(out) == {250, 900}


def test_frame_zero_is_never_a_skip(tmp_path):
    """It has no predecessor, so its 'no overlap' says nothing about loss."""
    out = _crops_manifest(tmp_path, [{"frame_number": 0, "n_new_lines": None}])
    assert ds.load_skipped_frames(out) == set()


def test_a_missing_manifest_yields_no_skips(tmp_path):
    assert ds.load_skipped_frames(tmp_path) == set()


def test_skip_flags_only_the_rows_on_those_frames():
    df = ds.build_damage_table([
        hit(100, "Iks Yapunac", 400),
        hit(250, "Iks Yapunac", 380),
        hit(250, "Mitmah Scout", 420),
        hit(400, "Mitmah Scout", 410),
    ])
    flagged = ds._flag_skipped_frames(df, {250})
    assert flagged.loc[flagged["frame"] == 250, "skip"].all()
    assert not flagged.loc[flagged["frame"] != 250, "skip"].any()


def test_the_skip_column_exists_even_with_nothing_to_flag():
    """The table's shape must not depend on whether a manifest was found."""
    df = ds.build_damage_table([hit(100, "Iks Yapunac", 400)])
    assert "skip" in df.columns
    assert not df["skip"].any()
    assert not ds._flag_skipped_frames(df, set())["skip"].any()


def _cast(frame, player, spell):
    return {"frame": frame, "player": player, "spell": spell}


def test_your_hits_take_only_your_own_casts():
    """A bystander casting on the same frame must not be credited."""
    df = ds.build_damage_table([hit(100, "Iks Yapunac", 400), hit(140, "Iks Yapunac", 400)])
    casts = [_cast(100, "Passing Knight", "exori gran"), _cast(100, "Some Mage", "exevo vis hur"),
             _cast(140, "Passing Knight", "exori")]
    out = ds._assign_spell_sources(df, casts, you="some mage")
    assert out["source"].fillna("").tolist() == ["exevo vis hur", ""]


def test_your_name_may_be_misread_in_a_cast():
    df = ds.build_damage_table([hit(100, "Iks Yapunac", 400)])
    out = ds._assign_spell_sources(df, [_cast(100, "Ashiok Planes alker", "exevo vis hur")],
                                   you="ashiok planeswalker")
    assert out["source"].tolist() == ["exevo vis hur"]


def test_without_your_name_any_unnamed_caster_counts():
    df = ds.build_damage_table([hit(100, "Iks Yapunac", 400)])
    out = ds._assign_spell_sources(df, [_cast(100, "Some Mage", "exevo vis hur")])
    assert out["source"].tolist() == ["exevo vis hur"]
