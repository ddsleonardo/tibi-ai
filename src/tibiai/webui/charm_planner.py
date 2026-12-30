"""
Which charm to put on which creature of a hunt that is being planned.

Every unlocked charm is priced on every creature of the hunt: what it is
expected to add per ``PER_KILLS`` kills of that mix. How a kill of each creature
goes (attacks, damage, damage taken) is the character's own average over their
latest recordings of it. The charms are then spread over the creatures so that
the total is highest. A creature holds one major and one minor charm, and a
charm sits on one creature.

Chances and effects are TibiaWiki's (https://tibiawiki.dev/api/charms?expand=true).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime

import pandas as pd

from tibiai import paths
from tibiai.core import db
from tibiai.webui import report, videos_meta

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

# The plan's figures are for this many kills, shared out by the hunt's mix.
PER_KILLS = 1000
# Recordings averaged per creature, newest first: older ones are a weaker character.
RECENT = 3
# Fewer attacks than this and a recording says little about the creature.
MIN_ATTACKS = 20
# Crits needed on one spell and creature before their size is trusted.
MIN_CRITS = 5
# The game's own crit bonus, for recordings with too few crits to measure one.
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


def _facts(df: pd.DataFrame) -> tuple[dict[str, dict], dict]:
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
    damage = df.groupby("creature")["amount"].sum()
    # A proc that kills swallows the log line of the hit it came from.
    lost = df[proc & df["killed"]].groupby("creature").size()

    out = {}
    for name, n in hits.groupby("creature").size().items():
        out[str(name)] = {
            "attacks": int(n + lost.get(name, 0)),
            "kills":   int(kills.get(name, 0)),
            "damage":  int(damage[name]),
            "base":    float(base[name]),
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
    return None if f[amount] is None else strength * f[amount]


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
# What a kill looks like, from the character's recordings
# ---------------------------------------------------------------------------

def _recorded_at(hunt: dict) -> datetime:
    try:
        return videos_meta.recorded_at(hunt["stem"])
    except OSError:   # no date in the name, and the video file is not there to ask
        return datetime.min


def _recordings(conn) -> list[dict]:
    """Every hunt in the DB, newest first, with who fought what in it."""
    hunts = {r["id"]: {"id": r["id"], "stem": r["stem"], "hits": {}}
             for r in conn.execute("SELECT id, stem FROM videos")}
    disp = {i: report._player_display_map(h["stem"]) for i, h in hunts.items()}
    for r in conn.execute("SELECT video_id, player, creature, COUNT(*) AS n FROM damage "
                          "WHERE player IS NOT NULL AND creature IS NOT NULL "
                          "GROUP BY video_id, player, creature"):
        who = disp[r["video_id"]].get(r["player"], r["player"])
        hunts[r["video_id"]]["hits"].setdefault(who, {})[r["creature"]] = r["n"]
    return sorted((h for h in hunts.values() if h["hits"]), key=_recorded_at, reverse=True)


def characters() -> list[str]:
    """Who can be planned for: everyone recorded, most recordings first."""
    conn = db.connect()
    try:
        seen = Counter(who for h in _recordings(conn) for who in h["hits"])
    finally:
        conn.close()
    return [who for who, _ in seen.most_common()]


def _measure(conn, hunt: dict, player: str, gut: bool) -> tuple[dict[str, dict], dict]:
    """``_facts`` for one recording, plus what the creatures did in return."""
    disp = report._player_display_map(hunt["stem"])

    def mine(df: pd.DataFrame) -> pd.DataFrame:
        return df[df["player"].map(lambda p: disp.get(p, p)) == player]

    damage = db.load_damage(conn, hunt["id"])
    facts, crit = _facts(mine(damage))
    # Everyone's kills: a hunt's mix counts what died, whoever killed it.
    died = damage[report._as_bool(damage["kill"])].groupby("creature").size()
    taken = mine(db.load_damage_taken(conn, hunt["id"])).groupby("creature")["amount"].sum()
    drained = mine(db.load_mana_drain(conn, hunt["id"])).groupby("creature")["amount"].sum()
    products = _products_value(hunt["stem"]) if gut else {}
    for name, f in facts.items():
        f |= {"died": int(died.get(name, 0)), "taken": int(taken.get(name, 0)),
              "drained": int(drained.get(name, 0)), "products": products.get(name, 0)}
    return facts, crit


def _per_kill(player: str, wanted: list[dict], gut: bool) -> tuple[dict[str, dict], dict]:
    """{creature: its facts for one kill} for the wiki records in ``wanted``.

    A creature the character has no recording of is sized by its HP, at the
    attacks and damage per HP of their latest hunts. What it would deal, drain
    or drop stays unknown (None).
    """
    conn = db.connect()
    try:
        hunts = [h for h in _recordings(conn) if player in h["hits"]]
        measured: dict[int, tuple[dict[str, dict], dict]] = {}

        def facts_of(hunt: dict) -> dict[str, dict]:
            if hunt["id"] not in measured:
                measured[hunt["id"]] = _measure(conn, hunt, player, gut)
            return measured[hunt["id"]][0]

        out = {}
        for c in wanted:
            used = []
            for h in hunts:
                name = next((n for n in h["hits"][player] if n.lower() == c["name"].lower()), None)
                if name is None or h["hits"][player][name] < MIN_ATTACKS or len(used) == RECENT:
                    continue
                f = facts_of(h).get(name)
                if f and f["attacks"] >= MIN_ATTACKS and f["died"]:
                    used.append(f)
            if used:
                died = sum(f["died"] for f in used)
                out[c["name"]] = {k: sum(f[k] for f in used) / died for k in used[0]}
                out[c["name"]]["recordings"] = len(used)

        if len(out) < len(wanted):
            hp = {c["name"].lower(): c["hp"] for c in _wiki() if c.get("hp")}
            seen = [(f, hp[n.lower()]) for h in hunts[:RECENT] for n, f in facts_of(h).items()
                    if f["died"] and n.lower() in hp]
            total = sum(f["died"] * h for f, h in seen)
            for c in wanted:
                if c["name"] not in out and c.get("hp") and total:
                    out[c["name"]] = {
                        k: sum(f[k] for f, _ in seen) / total * c["hp"]
                        for k in ("attacks", "damage", "base")
                    } | {"kills": sum(f["kills"] for f, _ in seen) / sum(f["died"] for f, _ in seen),
                         "taken": None, "drained": None, "products": None, "recordings": 0}
    finally:
        conn.close()

    crits = [(sum(f["attacks"] for f in facts.values()), crit) for facts, crit in measured.values()]
    n = sum(w for w, _ in crits)
    crit = {k: sum(w * c[k] for w, c in crits) / n for k in ("rate", "bonus")} if n else {}
    return out, crit


def _wiki() -> list[dict]:
    return json.loads(paths.CREATURES_JSON.read_text()) if paths.CREATURES_JSON.exists() else []


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------

def build_plan(player: str, mix: dict[str, float]) -> dict:
    """The charms ``player`` should set for a hunt of ``mix`` ({creature: kills}).

    Damage charms are placed first, for the most damage. Dodge saves damage
    instead of dealing it, so it takes the best creature left. Minor charms each
    count in their own unit, so they are placed to lose the smallest share of
    what each could do on its best creature.
    """
    settings = load_settings(player)
    tiers = {c: t for c, t in settings["tiers"].items() if c in CHARMS}

    share = {name.lower(): n for name, n in mix.items() if n > 0}
    wanted = [c for c in _wiki() if c["name"].lower() in share]
    facts, crit = _per_kill(player, wanted, "gut" in tiers) if wanted else ({}, {})
    total = sum(share.values())
    for c in wanted:
        if f := facts.get(c["name"]):
            kills = PER_KILLS * share[c["name"].lower()] / total
            for key, v in f.items():
                if key != "recordings" and v is not None:
                    f[key] = v * kills
            f["wiki"] = c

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

    rows = [{
        "charm":    charm,
        "kind":     "major" if charm in MAJOR else "minor",
        "tier":     tier,
        "unit":     UNITS.get(charm, "damage"),
        "creature": plan.get(charm),
        "value":    values[charm].get(plan.get(charm)),
        "values":   values[charm],
    } for charm, tier in tiers.items()]
    rows.sort(key=lambda r: (r["kind"], r["unit"] != "damage", -(r["value"] or 0)))

    return {
        "per_kills": PER_KILLS,
        "damage": sum(f["damage"] for f in facts.values()),
        "creatures": [{"name": n, "recordings": f["recordings"]}
                      for n, f in sorted(facts.items(), key=lambda kv: -kv[1]["damage"])],
        "unknown": [name for name in mix if name.lower() not in {n.lower() for n in facts}],
        "rows": rows,
    }
