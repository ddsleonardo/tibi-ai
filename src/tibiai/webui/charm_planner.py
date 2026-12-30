"""
Which charm to put on which creature, judged on one analysed hunt.

Every unlocked charm is priced on every creature the player fought: what it
would have been expected to add had it been set there for the whole hunt. The
charms are then spread over the creatures so that the total is highest. A
creature holds one major and one minor charm, and a charm sits on one creature.

Chances and effects are TibiaWiki's (https://tibiawiki.dev/api/charms?expand=true).
"""

from __future__ import annotations

import json

import pandas as pd

from tibiai import paths
from tibiai.core import db
from tibiai.webui import report

# The element each elemental charm deals.
ELEMENTAL = {
    "zap": "energy", "freeze": "ice", "enflame": "fire", "poison": "earth",
    "curse": "death", "divine wrath": "holy", "wound": "physical",
}
# Strength at tiers 1-3, in %: a trigger chance, or the size of a passive bonus.
MAJOR = {
    **{name.removesuffix(" charm"): t for name, t in report.CHARM_TIERS.items()},
    "savage blow": [20.0, 40.0, 44.0],
    "parry": [5.0, 10.0, 11.0],
    "dodge": [5.0, 10.0, 11.0],
}
MINOR = {
    "vampiric embrace": [1.6, 2.4, 3.2],
    "void's call":      [0.8, 1.2, 1.6],
    "void inversion":   [20.0, 30.0, 40.0],
    "gut":              [6.0, 9.0, 12.0],
}
CHARMS = MAJOR | MINOR
UNITS = {"dodge": "damage avoided", "vampiric embrace": "HP leeched",
         "void's call": "mana leeched", "void inversion": "mana drain turned",
         "gut": "gold"}

# Fewer attacks than this and the creature is a passer-by, not worth a charm.
MIN_ATTACKS = 20
# Crits needed on one spell and creature before their size is trusted.
MIN_CRITS = 5
# The game's own crit bonus, for a hunt with too few crits to measure one.
DEFAULT_CRIT_BONUS = 0.5
_PRODUCT_CLASS = "Plants, Animal Products, Food and Drink"


# ---------------------------------------------------------------------------
# What the player has unlocked
# ---------------------------------------------------------------------------

def _all_settings() -> dict:
    try:
        data = json.loads(paths.CHARMS.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(player: str) -> dict:
    """One character's unlocked charms ({charm: tier}), level, max HP and mana."""
    empty = {"tiers": {}, "level": None, "max_hp": None, "max_mana": None}
    return empty | _all_settings().get(player.lower(), {})


def save_settings(player: str, settings: dict) -> dict:
    data = _all_settings()
    data[player.lower()] = settings
    paths.CHARMS.parent.mkdir(parents=True, exist_ok=True)
    paths.CHARMS.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return load_settings(player)


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------

def _crit_bonus(hits: pd.DataFrame) -> float | None:
    """How much more a crit deals than a plain hit, like for like.

    Compared within one spell on one creature. Killing blows are left out:
    they are cut to the HP the creature had left.
    """
    crit = expected = 0.0
    for _, g in hits[~hits["killed"]].groupby(["source", "creature"]):
        crits, plain = g.loc[g["crit"], "amount"], g.loc[~g["crit"], "amount"]
        if min(len(crits), len(plain)) >= MIN_CRITS:
            crit += crits.sum()
            expected += plain.mean() * len(crits)
    return max(0.0, float(crit / expected) - 1) if expected else None


def _products_value(stem: str) -> dict[str, float]:
    """{creature: NPC value of the creature products it dropped}."""
    products = set()
    if paths.ITEMS_JSON.exists():
        for it in json.loads(paths.ITEMS_JSON.read_text()):
            name = (it.get("name") or "").lower()
            # The wiki files potions under the same class.
            if it.get("objectclass") == _PRODUCT_CLASS and "potion" not in name:
                products.add(name)
    return {
        row["creature"]: sum(i["value_total"] for i in row["items"]
                             if i["item"].strip().lower() in products)
        for row in report.build_loot_summary(stem).get("rows", [])
    }


def _facts(df: pd.DataFrame, creatures: dict[str, dict]) -> tuple[dict[str, dict], dict]:
    """What the hunt says about each creature, and about the player's crits.

    ``base`` is the damage dealt to the creature with every crit bonus taken
    back out, which is what the crit charms scale.
    """
    tags = df["charms"].map(report._split_charms)
    proc = tags.map(lambda cs: any(c not in report.CRIT_CHARMS for c in cs))
    reflect = df["source"].fillna("").str.lower() == report.REFLECT_SOURCE
    df = df.assign(
        crit=report._as_bool(df["critical"]), killed=report._as_bool(df["kill"]),
        low=tags.map(lambda cs: "low blow charm" in cs),
        savage=tags.map(lambda cs: "savage blow charm" in cs),
    )
    hits = df[~proc & ~reflect]

    # Savage Blow inflates every crit on its creature, so it is measured apart.
    savaged = hits["creature"].isin(hits.loc[hits["savage"], "creature"].unique())
    bonus = _crit_bonus(hits[~savaged])
    bonus = DEFAULT_CRIT_BONUS if bonus is None else bonus
    savage_bonus = _crit_bonus(hits[savaged])
    savage_bonus = bonus if savage_bonus is None else savage_bonus

    rolls = hits.assign(own=hits["crit"] & ~hits["low"]).groupby(
        [*report._ATTACK_KEY, "creature"], dropna=False)["own"].max()
    crit = {"rate": float(rolls.mean()) if len(rolls) else 0.0, "bonus": bonus}

    scale = 1 + hits["crit"] * bonus
    scale = scale.mask(hits["savage"], 1 + savage_bonus)
    base = (hits["amount"] / scale).groupby(hits["creature"]).sum()

    kills = df[df["killed"]].groupby("creature").size()
    # A proc that kills swallows the log line of the hit it came from.
    lost = df[proc & df["killed"]].groupby("creature").size()

    out = {}
    for name, n in hits.groupby("creature").size().items():
        out[str(name)] = {
            "attacks": int(n + lost.get(name, 0)),
            "kills":   int(kills.get(name, 0)),
            "damage":  int(df.loc[df["creature"] == name, "amount"].sum()),
            "base":    float(base[name]),
            "wiki":    creatures.get(str(name).lower(), {}),
        }
    return out, crit


def _value(charm: str, tier: int, f: dict, crit: dict, settings: dict,
           carnage_mod: float) -> float | None:
    """What the charm is expected to add on this creature. None if unknowable."""
    strength = CHARMS[charm][tier - 1] / 100
    hp, level = f["wiki"].get("hp"), settings.get("level")

    if charm in ELEMENTAL:
        mod = f["wiki"].get(f"mod_{ELEMENTAL[charm]}")
        if not hp or mod is None:
            return None
        hit = hp * 0.05
        if level:
            hit = min(hit, 2 * level)
        return strength * f["attacks"] * hit * mod / 100
    if charm in ("overpower", "overflux"):
        pool, share = (("max_hp", 0.05) if charm == "overpower" else ("max_mana", 0.025))
        if not hp or not settings.get(pool):
            return None
        return strength * f["attacks"] * min(settings[pool] * share, hp * 0.08)
    if charm == "carnage":
        if not hp:
            return None
        hit = hp * 0.15
        if level:
            hit = min(hit, 6 * level)
        return strength * f["kills"] * hit * carnage_mod
    if charm == "low blow":    # only gets its turn when the attack did not crit by itself
        return strength * (1 - crit["rate"]) * crit["bonus"] * f["base"]
    if charm == "savage blow":
        return crit["rate"] * strength * f["base"]
    amount = {"dodge": "taken", "parry": "taken", "vampiric embrace": "damage",
              "void's call": "damage", "void inversion": "drained", "gut": "products"}[charm]
    return strength * f[amount]


def assign(values: dict[str, dict[str, float]]) -> dict[str, str]:
    """{charm: creature} with the highest total, given {charm: {creature: value}}.

    Tries every set of charms, one creature at a time; there are at most a
    dozen charms, so that stays small.
    """
    charms = list(values)
    best: dict[int, tuple[float, dict[str, str]]] = {0: (0.0, {})}
    for creature in sorted({c for row in values.values() for c in row}):
        nxt = dict(best)
        for used, (total, plan) in best.items():
            for i, charm in enumerate(charms):
                gain = values[charm].get(creature) or 0
                if used & (1 << i) or gain <= 0:
                    continue
                key = used | (1 << i)
                if key not in nxt or total + gain > nxt[key][0]:
                    nxt[key] = (total + gain, plan | {charm: creature})
        best = nxt
    return max(best.values(), key=lambda b: b[0])[1]


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------

def build_plan(stem: str, player: str) -> dict:
    """The charms ``player`` should have used in this hunt, and what each is worth.

    Damage charms are placed first, for the most damage. Dodge saves damage
    instead of dealing it, so it takes the best creature left. Minor charms each
    count in their own unit, so they are placed to lose the smallest share of
    what each could do on its best creature.
    """
    conn = db.connect()
    try:
        vid = db.video_id_for(conn, stem)
        if vid is None:
            return {"ready": False, "reason": "no data for this video in the DB"}
        frames = {"damage": db.load_damage(conn, vid), "taken": db.load_damage_taken(conn, vid),
                  "drained": db.load_mana_drain(conn, vid)}
    finally:
        conn.close()

    disp = report._player_display_map(stem)
    mine = {k: d[d["player"].map(lambda p: disp.get(p, p)) == player] for k, d in frames.items()}
    settings = load_settings(player)
    tiers = {c: t for c, t in settings["tiers"].items() if c in CHARMS}

    wiki = {}
    if paths.CREATURES_JSON.exists():
        wiki = {c["name"].lower(): c for c in json.loads(paths.CREATURES_JSON.read_text())}
    facts, crit = _facts(mine["damage"], wiki) if len(mine["damage"]) else ({}, {})
    facts = {n: f for n, f in facts.items() if f["attacks"] >= MIN_ATTACKS}

    products = _products_value(stem) if "gut" in tiers else {}
    for key in ("taken", "drained"):
        totals = mine[key].groupby("creature")["amount"].sum()
        for name, f in facts.items():
            f[key] = int(totals.get(name, 0))
    for name, f in facts.items():
        f["products"] = products.get(name, 0)

    # Carnage hits whatever stands next to the kill, so its resistance is the
    # hunt's average one, not the dead creature's.
    known = [(f["attacks"], f["wiki"]["mod_physical"]) for f in facts.values()
             if f["wiki"].get("mod_physical") is not None]
    carnage_mod = (sum(n * m for n, m in known) / sum(n for n, _ in known) / 100) if known else 1.0

    values = {
        charm: {name: v for name, f in facts.items()
                if (v := _value(charm, tier, f, crit, settings, carnage_mod)) is not None}
        for charm, tier in tiers.items()
    }

    plan = assign({c: v for c, v in values.items() if c in MAJOR and c != "dodge"})
    if "dodge" in values:
        left = {n: v for n, v in values["dodge"].items() if n not in plan.values()}
        plan |= assign({"dodge": left})
    minor = {c: v for c, v in values.items() if c in MINOR and max(v.values(), default=0) > 0}
    plan |= assign({c: {n: x / max(v.values()) for n, x in v.items()} for c, v in minor.items()})

    used: dict[str, list[str]] = {}
    tagged = mine["damage"][["creature", "charms"]].dropna().drop_duplicates()
    for creature, cell in tagged.itertuples(index=False):
        for charm in report._split_charms(cell):
            on = used.setdefault(charm.removesuffix(" charm"), [])
            if creature not in on:
                on.append(creature)

    rows = [{
        "charm":    charm,
        "kind":     "major" if charm in MAJOR else "minor",
        "tier":     tier,
        "unit":     UNITS.get(charm, "damage"),
        "creature": plan.get(charm),
        "value":    values[charm].get(plan.get(charm)),
        "used_on":  used.get(charm, []),
        "values":   values[charm],
    } for charm, tier in tiers.items()]
    rows.sort(key=lambda r: (r["kind"], r["unit"] != "damage", -(r["value"] or 0)))

    return {
        "ready": True,
        "crit": crit or None,
        "damage": int(mine["damage"]["amount"].sum()),
        "creatures": [{"name": n, "attacks": f["attacks"], "kills": f["kills"], "damage": f["damage"]}
                      for n, f in sorted(facts.items(), key=lambda kv: -kv[1]["damage"])],
        "rows": rows,
    }
