"""The charm planner: what each charm is worth, and who gets which."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from tibiai import paths
from tibiai.core import db
from tibiai.webui import charm_planner as cp
from tibiai.webui import report


def hit(i, creature="Troll", amount=100, **extra):
    return {"damage_id": i, "frame": i, "timestamp": f"{i}.00", "game_time": "00:01:00",
            "player": "you", "creature": creature, "amount": amount, "critical": False,
            "source": "exori", "kill": False, "charms": None, **extra}


@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")
    monkeypatch.setattr(report, "output_dir", lambda stem: tmp_path)
    monkeypatch.setattr(paths, "CHARMS", tmp_path / "charms.json")
    creatures = tmp_path / "creatures.json"
    creatures.write_text(json.dumps([
        {"name": "Troll", "hp": 1000, "mod_fire": 110.0, "mod_ice": 100.0, "mod_physical": 100.0},
        {"name": "Ogre", "hp": 1000, "mod_fire": 100.0, "mod_ice": 0.0, "mod_physical": 100.0},
    ]))
    monkeypatch.setattr(paths, "CREATURES_JSON", creatures)

    def _plan(rows, tiers, taken=(), **stats):
        """Plan the very mix that was recorded, so the figures are the hunt's own."""
        # One kill each, of someone else's, so that attacks per kill are known.
        names = sorted({r["creature"] for r in rows})
        died = [hit(9000 + i, n, player="Ann", kill=True) for i, n in enumerate(names)]
        db.ingest_damage("hunt", pd.DataFrame(rows + died))
        if taken:
            db.ingest_damage_taken("hunt", pd.DataFrame(taken))
        cp.save_settings("you", {"tiers": tiers, **stats})
        kills = {n: sum(r["kill"] for r in rows + died if r["creature"] == n) for n in names}
        monkeypatch.setattr(cp, "PER_KILLS", sum(kills.values()))
        out = cp.build_plan("you", kills)
        json.dumps(out)   # it is served as JSON
        return {r["charm"]: r for r in out["rows"]}
    return _plan


TROLLS = [hit(i) for i in range(100)]
OGRES = [hit(1000 + i, "Ogre") for i in range(80)]


def test_elemental_charm_follows_hp_and_resistance(plan):
    rows = plan(TROLLS + OGRES, {"enflame": 2, "freeze": 1})
    assert rows["enflame"]["values"] == pytest.approx({"Troll": 550, "Ogre": 400})
    assert rows["freeze"]["values"] == pytest.approx({"Troll": 250, "Ogre": 0})


def test_total_counts_over_each_charms_own_best(plan):
    """Fire is best on trolls, but only fire works on ogres."""
    rows = plan(TROLLS + OGRES, {"enflame": 2, "freeze": 2})
    assert rows["enflame"]["creature"] == "Ogre"
    assert rows["freeze"]["creature"] == "Troll"


def test_level_and_creature_hp_cap_the_damage(plan):
    rows = plan(TROLLS, {"enflame": 2, "overpower": 2}, level=10, max_hp=9999)
    assert rows["enflame"]["values"]["Troll"] == pytest.approx(10 * 20 * 1.1)
    assert rows["overpower"]["values"]["Troll"] == pytest.approx(10 * 80)


def test_overflux_needs_the_max_mana(plan):
    assert plan(TROLLS, {"overflux": 1})["overflux"]["values"] == {}


def test_crit_charms_scale_the_damage_without_crits(plan):
    crits = [hit(500 + i, amount=150, critical=True) for i in range(25)]
    rows = plan(TROLLS[:75] + crits, {"low blow": 2, "savage blow": 2})
    # 25% crits worth +50%, on a base of 100 x 100.
    assert rows["low blow"]["values"]["Troll"] == pytest.approx(0.08 * 0.75 * 0.5 * 10_000)
    assert rows["savage blow"]["values"]["Troll"] == pytest.approx(0.25 * 0.4 * 10_000)


def test_crit_charms_already_in_use_do_not_feed_themselves(plan):
    crits = [hit(500 + i, amount=150, critical=True) for i in range(25)]
    low = [hit(600 + i, amount=150, critical=True, charms="low blow charm") for i in range(25)]
    ogres = [hit(2000 + i, "Ogre") for i in range(75)]
    savage = [hit(3000 + i, "Ogre", 190, critical=True, charms="savage blow charm") for i in range(25)]
    rows = plan(TROLLS[:50] + crits + low + ogres + savage, {"savage blow": 2})
    # Both creatures took a base of 100 x 100, with 50 own crits in 200 attacks.
    assert rows["savage blow"]["values"] == pytest.approx({"Troll": 1000, "Ogre": 1000})


def test_procs_and_reflection_are_not_attacks(plan):
    extra = [hit(700 + i, charms="zap charm") for i in range(5)]
    extra += [hit(800 + i, source="damage reflection") for i in range(50)]
    extra += [hit(900, charms="zap charm", kill=True)]   # hides the hit it came from
    rows = plan(TROLLS + extra, {"freeze": 2})
    assert rows["freeze"]["values"]["Troll"] == pytest.approx(0.1 * 101 * 50)


def test_dodge_takes_a_creature_the_damage_charms_left(plan):
    taken = [{"frame": 1, "timestamp": "0.00", "game_time": "00:01:00", "player": "you",
              "creature": c, "amount": a, "log_pos": i}
             for i, (c, a) in enumerate([("Troll", 5000), ("Ogre", 1000)])]
    rows = plan(TROLLS + OGRES, {"enflame": 2, "dodge": 2}, taken)
    assert rows["enflame"]["creature"] == "Troll"
    assert (rows["dodge"]["creature"], rows["dodge"]["value"]) == ("Ogre", pytest.approx(100))


def test_a_minor_charm_shares_the_creature(plan):
    rows = plan(TROLLS, {"enflame": 1, "vampiric embrace": 1})
    assert rows["enflame"]["creature"] == rows["vampiric embrace"]["creature"] == "Troll"


def test_more_charms_than_creatures_leaves_the_weakest_out(plan):
    rows = plan(TROLLS, {"enflame": 2, "freeze": 2})
    assert rows["enflame"]["creature"] == "Troll"
    assert rows["freeze"]["creature"] is None


def test_settings_are_kept_per_character(plan):
    cp.save_settings("Ann", {"tiers": {"zap": 3}})
    cp.save_settings("Bob", {"tiers": {"gut": 1}})
    assert cp.load_settings("ann")["tiers"] == {"zap": 3}
    assert cp.load_settings("nobody") == {"tiers": {}, "level": None, "max_hp": None, "max_mana": None}


def ingest(stem, *rows):
    db.ingest_damage(stem, pd.DataFrame([r for part in rows for r in part]))


def fight(creature, attacks, kills, **extra):
    """``attacks`` hits on a creature, the last ``kills`` of them deadly."""
    return [hit(i, creature, kill=i >= attacks - kills, **extra) for i in range(attacks)]


def enflame(mix):
    return cp.build_plan("you", mix)["rows"][0]["values"]


def test_the_mix_decides_the_kills(plan):
    ingest("hunt", fight("Troll", 100, 10), [hit(500 + i, "Ogre", kill=i >= 60) for i in range(80)])
    cp.save_settings("you", {"tiers": {"enflame": 2}})
    # 10 attacks a troll and 4 an ogre, at 10% for 55 and 50.
    assert enflame({"Troll": 3, "ogre": 1}) == pytest.approx({"Troll": 750 * 55, "Ogre": 250 * 4 * 5})


def test_only_the_latest_recordings_count(plan):
    ingest("2026-01-01_10-00-00", fight("Troll", 1000, 10))
    for day in (2, 3, 4):
        ingest(f"2026-01-0{day}_10-00-00", fight("Troll", 50, 10))
    cp.save_settings("you", {"tiers": {"enflame": 2}})
    assert enflame({"Troll": 1}) == pytest.approx({"Troll": 1000 * 5 * 5.5})


def test_an_unrecorded_creature_is_sized_by_its_hp(plan):
    ingest("hunt", fight("Troll", 100, 10))
    cp.save_settings("you", {"tiers": {"enflame": 2, "dodge": 2}})
    out = cp.build_plan("you", {"Ogre": 1, "Nobody": 1})
    assert out["creatures"] == [{"name": "Ogre", "recordings": 0}]
    assert out["unknown"] == ["Nobody"]
    values = {r["charm"]: r["values"] for r in out["rows"]}
    assert values["enflame"] == pytest.approx({"Ogre": 500 * 10 * 5})   # same HP as a troll
    assert values["dodge"] == {}   # how hard it hits is not known


def test_a_party_members_kills_count_towards_the_mix(plan):
    ingest("hunt", fight("Troll", 100, 10), [hit(500 + i, player="Ann", kill=True) for i in range(10)])
    cp.save_settings("you", {"tiers": {"enflame": 2}})
    assert enflame({"Troll": 1}) == pytest.approx({"Troll": 1000 * 5 * 5.5})


def test_nothing_recorded(plan):
    db.connect().close()
    assert cp.characters() == []
    assert cp.build_plan("you", {"Troll": 1})["creatures"] == []
