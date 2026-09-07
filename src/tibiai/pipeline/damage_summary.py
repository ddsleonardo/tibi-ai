"""
Build a damage summary table from battle_log.json and spell_log.json.

Usage:
    tibiai damage <video_path>
    tibiai damage <video_path> [--output-dir output/<video>/]

Produces output/<video>/damage.csv.
"""

import argparse
import bisect
import contextlib
import json
import re
import sys
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd

from tibiai.paths import SPELLS_JSON
from tibiai.paths import output_dir as output_dir_for

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DAMAGE_TYPES   = {"damage_dealt", "damage_dealt_by_player"}
HEAL_TYPE      = "creature_heal"   # "A betrayed wraith healed itself for 537 hitpoints."
EXP_GAINED     = "experience_gained"
# "You lose 67 mana due to an attack by a lost berserker", plus the two names
# the same line for somebody else has carried as postprocess was reworked.
MANA_DRAIN_TYPES = {"mana_drain", "player_mana_drain", "mana_drain_by_player"}
_RECOVERY_TYPES = {"passive_heal", "mana_gained"}

DAMAGE_RUNES = {
    "great fireball", "avalanche", "stone shower", "thunderstorm",
    "sudden death",
}

# Reflection is a passive counter-hit, not a cast: it never gets rune/spell
# attribution, and it is exempt from the min_damage cut (individual procs are
# small — median ~32 — so the cut would erase the whole mechanic).
REFLECT_BONUS = "damage reflection"
REFLECT_SOURCE = "damage reflection"
REFLECT_ELEMENT = "physical"  # reflection dealt to creatures is always physical

RUNE_ATTRIBUTION_FRAMES  = 12  # max frames between item_use and damage
SPELL_ATTRIBUTION_FRAMES = 0   # spells and their damage appear on the same frame

# Death Echo strikes twice off a single cast: on impact, then again one second
# later for half the damage, repeating the first strike's crit. Only the impact
# has a cast line in the local chat, so frame-equality spell attribution — which
# needs one — can never see the delayed strike. Window is expressed in seconds
# rather than frames so it holds whatever the video's fps.
ECHO_SPELL       = "exevo mort ora"   # Death Echo
ECHO_DELAY_RANGE = (0.90, 1.20)  # observed 0.98-1.08s; the upper slack is
                                 # harvest lag (the log line lands on the next
                                 # frame the change detector fires on)
ECHO_RATIO       = 0.50          # second strike / first strike, per creature
ECHO_RATIO_TOL   = 0.02          # OCR + the game's own rounding

_NON_DAMAGE_SPELLS = {"exori kor", "exori moe"}

_CHARM_RE = re.compile(r'(\w[\w ]*charm)', re.IGNORECASE)

MIN_DAMAGE = 50  # drop hits ≤ this (DoT ticks / negligible hits); override with --min-damage

RUNE_ELEMENT: dict[str, str] = {
    "great fireball": "fire",
    "avalanche":      "ice",
    "stone shower":   "earth",
    "thunderstorm":   "energy",
    "sudden death":   "death",
}

EXPOSE_WEAKNESS_BONUS = 0.04  # flat boost to creature's elemental sensitivity


# ---------------------------------------------------------------------------
# Damage table builder
# ---------------------------------------------------------------------------

# Column order of the table build_damage_table() produces. Naming them keeps a
# hunt with no qualifying hits shaped like every other one, so the CSV still
# gets a header and the DB ingest still finds its columns.
_DAMAGE_TABLE_COLS = [
    "damage_id", "frame", "timestamp", "game_time", "player", "creature",
    "amount", "critical", "source", "kill", "bonus_raw", "is_bounty",
    "is_prey", "is_exposed", "charms", "recovery_hp", "recovery_mana",
    "skip",
]


def build_damage_table(entries: list[dict], min_damage: int = MIN_DAMAGE) -> pd.DataFrame:
    """Build one row per damage hit from battle_log entries.

    damage_id groups by frame only — all hits on the same frame share an ID,
    since same-frame hits must come from the same source (rune or spell).
    (:func:`_assign_echo_second_hits` later reissues a few of these: Death
    Echo's delayed strike joins the id of the cast it came from, so the id is
    one *attack* rather than strictly one frame.)
    """
    rows = []
    damage_id   = 0
    prev_frame  = None

    pending_rune: str | None = None
    pending_frame: int = 0
    rune_attributed_frame: int | None = None

    for i, e in enumerate(entries):
        if e["type"] == "item_use":
            item = e.get("item", "").lower().rstrip(". '\"")
            matched_rune = next((r for r in DAMAGE_RUNES if r in item), None)
            if matched_rune:
                pending_rune  = matched_rune
                pending_frame = e["frame"]
            else:
                pending_rune = None

        if e["type"] not in DAMAGE_TYPES:
            if e["type"] == EXP_GAINED and rows:
                rows[-1]["kill"] = True
            continue

        player = "you" if e["type"] == "damage_dealt" else e.get("player", "unknown")
        frame  = e["frame"]

        # Clear rune attribution tracking when moving to a new frame.
        # Only wipe pending_rune if it was set before (or at) the last
        # attributed frame — meaning it's the rune that was already consumed.
        # If it was set after, a new rune was used and should be kept.
        if rune_attributed_frame is not None and frame != rune_attributed_frame:
            if pending_frame <= rune_attributed_frame:
                pending_rune = None
            rune_attributed_frame = None

        bonus   = e.get("bonus") or ""
        bonus_l = bonus.lower()
        is_reflect = REFLECT_BONUS in bonus_l

        # Source: reflection is self-identifying and wins over any nearby rune;
        # everything else falls through to rune attribution here and spell
        # attribution later.
        source: str | None = None
        if is_reflect:
            source = REFLECT_SOURCE
        elif player == "you" and pending_rune is not None:
            if 0 <= frame - pending_frame <= RUNE_ATTRIBUTION_FRAMES:
                source                = pending_rune
                rune_attributed_frame = frame
            else:
                pending_rune = None

        # New damage_id when frame changes
        if frame != prev_frame:
            damage_id += 1
            prev_frame = frame

        charms  = _CHARM_RE.findall(bonus)

        # Collect on-hit recovery from immediately following entries (same frame).
        # Only applicable to your own hits — damage_dealt_by_player has no recovery.
        recovery_hp   = 0
        recovery_mana = 0
        if e["type"] == "damage_dealt":
            j = i + 1
            while j < len(entries) and entries[j]["type"] in _RECOVERY_TYPES:
                rec = entries[j]
                if rec["type"] == "passive_heal":
                    recovery_hp   += rec["amount"]
                elif rec["type"] == "mana_gained":
                    recovery_mana += rec["amount"]
                j += 1

        rows.append({
            "damage_id":    damage_id,
            "frame":        frame,
            "timestamp":    e["timestamp"],
            "game_time":    e["game_time"],
            "player":       player,
            "creature":     e["creature"],
            "amount":       e["amount"],
            "critical":     e.get("critical", False),
            "source":       source,
            "kill":         False,
            "bonus_raw":    bonus or None,
            "is_bounty":    "bounty" in bonus_l,
            "is_prey":      "prey"   in bonus_l,
            "is_exposed":   "expose" in bonus_l,
            "charms":       ", ".join(charms) if charms else None,
            "recovery_hp":  recovery_hp,
            "recovery_mana": recovery_mana,
            # Set by _flag_skipped_frames once the crops manifest is read; the
            # column exists from the start so the table's shape never varies.
            "skip":          False,
        })

    df = pd.DataFrame(rows, columns=_DAMAGE_TABLE_COLS)
    if df.empty:
        return df
    keep = (df["amount"] > min_damage) | (df["source"] == REFLECT_SOURCE)
    df = df[keep].reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# Creature healing
# ---------------------------------------------------------------------------

def build_healing_table(entries: list[dict],
                        exclude: list[str] | set[str] | None = None) -> pd.DataFrame:
    """One row per creature self-heal ("A betrayed wraith healed itself for N").

    A creature healing is the log telling us how much of our damage a monster
    just undid, so it is worth keeping next to the damage table — but it has no
    attacker and no attribution, hence its own flat table rather than a column.
    ``exclude`` drops creatures (summons) the damage table also drops.
    """
    skip = {c.lower() for c in (exclude or ())}
    rows = [{
        "frame":     e["frame"],
        "timestamp": e["timestamp"],
        "game_time": e["game_time"],
        "creature":  e["creature"],
        "amount":    e["amount"],
    } for e in entries
        if e.get("type") == HEAL_TYPE and str(e.get("creature", "")).lower() not in skip]
    return pd.DataFrame(rows, columns=["frame", "timestamp", "game_time",
                                       "creature", "amount"])


# ---------------------------------------------------------------------------
# Mana drain
# ---------------------------------------------------------------------------

# Mana Buffer is damage soaked by the mana pool, not a drain: it rides on the
# same log line but is an order of magnitude bigger (thousands against a median
# of ~90), so leaving it in would swamp every drain distribution it lands in.
_MANA_BUFFER = "mana buffer"


def build_mana_drain_table(entries: list[dict],
                           exclude: list[str] | set[str] | None = None) -> pd.DataFrame:
    """One row per mana-drain hit ("You lose 67 mana due to an attack by a N").

    The mirror image of the damage table — mana a creature took off a player —
    and like the heals it has no attribution to a spell, so it gets its own flat
    table. ``player`` is ``you`` for our own drains and the resolved name for
    anyone else's, matching how the damage table names players. ``exclude``
    drops creatures (summons) the damage table also drops.
    """
    skip = {c.lower() for c in (exclude or ())}
    rows = [{
        "frame":     e["frame"],
        "timestamp": e["timestamp"],
        "game_time": e["game_time"],
        "player":    e.get("player", "you"),
        "creature":  e["creature"],
        "amount":    e["amount"],
    } for e in entries
        if e.get("type") in MANA_DRAIN_TYPES
        and str(e.get("creature", "")).lower() not in skip
        and _MANA_BUFFER not in str(e.get("bonus") or "").lower()]
    return pd.DataFrame(rows, columns=["frame", "timestamp", "game_time",
                                       "player", "creature", "amount"])


# ---------------------------------------------------------------------------
# Spell attribution
# ---------------------------------------------------------------------------

def _assign_spell_sources(df: pd.DataFrame, spell_entries: list[dict]) -> pd.DataFrame:
    """Assign damage spells from spell_log to unassigned attacks, per player.

    Each player's damage rows are matched against spells cast by that same
    player. For 'you' rows, spells from any player not named in the damage
    table are used (since 'you' have no explicit name in the server log).
    Only considers exevo/exori spells, excluding _NON_DAMAGE_SPELLS.
    """
    # Build per-player spell frame maps
    spells_by_player: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    for e in spell_entries:
        spell = e.get("spell", "").lower().strip()
        if spell in _NON_DAMAGE_SPELLS:
            continue
        if spell.startswith("exevo") or spell.startswith("exori"):
            spells_by_player[e["player"]][e["frame"]].append(spell)

    if not spells_by_player:
        return df

    # Players explicitly named in the damage table (e.g. The Trooper)
    named_players = set(df[df["player"] != "you"]["player"].dropna().unique())

    # "you" = all spell_log players who are not named damage players
    your_frames: dict[int, list[str]] = defaultdict(list)
    for player, frame_map in spells_by_player.items():
        if player not in named_players:
            for frame, spells in frame_map.items():
                your_frames[frame].extend(spells)

    def _nearest_in(frame_map: dict[int, list[str]], frame: int) -> str | None:
        sf = sorted(frame_map)
        lo = bisect.bisect_left(sf,  frame - SPELL_ATTRIBUTION_FRAMES)
        hi = bisect.bisect_right(sf, frame + SPELL_ATTRIBUTION_FRAMES)
        candidates = sf[lo:hi]
        if not candidates:
            return None
        nearest = min(candidates, key=lambda f: abs(f - frame))
        return frame_map[nearest][0]

    df = df.copy()

    # Assign for "you"
    you_mask = (df["player"] == "you") & (df["source"].isna())
    if you_mask.any() and your_frames:
        df.loc[you_mask, "source"] = df.loc[you_mask, "frame"].apply(
            lambda f: _nearest_in(your_frames, f)
        )

    # Assign for each named player
    for player in named_players:
        if player not in spells_by_player:
            continue
        frame_map = spells_by_player[player]
        mask = (df["player"] == player) & (df["source"].isna())
        if mask.any():
            df.loc[mask, "source"] = df.loc[mask, "frame"].apply(
                lambda f, fm=frame_map: _nearest_in(fm, f)
            )

    return df


# ---------------------------------------------------------------------------
# Frame skips
# ---------------------------------------------------------------------------

def load_skipped_frames(output_dir: Path, region: str = "server_log") -> set[int]:
    """Frames the overlap pass could not tie to the one before it.

    `overlap_crops` records these as ``n_new_lines: None`` — a *full scroll*:
    the last line of the previous crop is nowhere in this one, so the window
    turned over completely between two harvested frames. One area spell landing
    on a screenful of creatures does that easily, since every kill contributes
    a damage line plus its heal, mana, experience and loot lines.

    It matters here because a full scroll is the one case where the log may
    have outrun the window: anything beyond the lines still on screen scrolled
    past unseen, so a frame flagged this way can be *missing* hits, and totals
    that lean on it are lower bounds.
    """
    manifest = output_dir / f"_crops_{region}" / "_manifest.json"
    if not manifest.exists():
        return set()
    with open(manifest) as f:
        entries = json.load(f)
    # Frame 0 is a full scroll by construction — there is no frame before it.
    return {e["frame_number"] for e in entries
            if e.get("n_new_lines") is None and e["frame_number"] != 0}


def _flag_skipped_frames(df: pd.DataFrame, skipped: set[int]) -> pd.DataFrame:
    """Mark rows whose frame overflowed the log window."""
    df = df.copy()
    df["skip"] = df["frame"].isin(skipped) if skipped else False
    return df


# ---------------------------------------------------------------------------
# Death Echo's delayed second strike
# ---------------------------------------------------------------------------

def _ts_seconds(ts: str) -> float:
    """Seconds into the video from a ``MM:SS.ss`` harvest timestamp."""
    parts = str(ts).split(":")
    try:
        return sum(float(p) * 60 ** i for i, p in enumerate(reversed(parts)))
    except ValueError:
        return float("nan")


def _echo_match_score(first: pd.DataFrame, second: pd.DataFrame) -> float:
    """Fraction of ``second``'s hits that read as a half-strength repeat of one
    in ``first``: same creature, same crit flag, at most half the damage.

    Pairing is greedy and consumes the largest eligible first-strike hit, so two
    hits on the same creature can't both claim it. The bound is one-sided —
    anything at or below half passes — because a second strike that kills is
    capped at the creature's remaining HP and lands *under* half.
    """
    pool: dict[tuple, list[int]] = defaultdict(list)
    for row in first.itertuples():
        pool[(row.creature, bool(row.critical))].append(row.amount)

    matched = 0
    for row in second.itertuples():
        key = (row.creature, bool(row.critical))
        eligible = [a for a in pool[key]
                    if a > 0 and row.amount / a <= ECHO_RATIO + ECHO_RATIO_TOL]
        if eligible:
            pool[key].remove(max(eligible))
            matched += 1
    return matched / len(second) if len(second) else 0.0


def _assign_echo_second_hits(df: pd.DataFrame) -> pd.DataFrame:
    """Attribute Death Echo's delayed second strike, per player.

    For every frame carrying an attributed Death Echo impact, look ~1s ahead for
    a frame whose hits are *all* still unattributed, and score the candidates on
    how well they read as a half-strength repeat. The best scorer is tagged with
    the echo's source and ``is_echo=True``; ties break toward a 1.00s delay.

    Candidate frames must be wholly unattributed. A frame that already carries
    an attributed hit belongs to a cast of its own, and stealing its leftovers
    would be guesswork — better to leave those few hits unsourced.

    The tagged hits also take on the impact's ``damage_id``, which is what makes
    one cast one attack for everything downstream: per-cast damage sums both
    strikes, and the repeated crit enters the rate as the single roll it is.

    Must run after :func:`_normalise_spell_sources`, which is what turns OCR'd
    cast words into the canonical ``ECHO_SPELL`` this matches on.
    """
    df = df.copy()
    df["is_echo"] = False
    if df.empty or not (df["source"] == ECHO_SPELL).any():
        return df

    lo, hi = ECHO_DELAY_RANGE

    for player in df["player"].dropna().unique():
        pdf = df[df["player"] == player]
        # iter() first: a GroupBy carries a `keys` attribute (the grouping spec,
        # here the string "frame"), so dict() takes it for a mapping and calls
        # that string. Handing dict() a plain iterator of pairs sidesteps it.
        by_frame = dict(iter(pdf.groupby("frame")))
        frames   = sorted(by_frame)
        # One timestamp per frame — every hit on a frame shares it.
        secs = {f: _ts_seconds(g["timestamp"].iloc[0]) for f, g in by_frame.items()}

        impacts = [f for f in frames if (by_frame[f]["source"] == ECHO_SPELL).any()]
        free    = [f for f in frames if by_frame[f]["source"].isna().all()]
        claimed: set[int] = set()

        for f in impacts:
            t = secs[f]
            i = bisect.bisect_left(free, f)  # frames are monotonic in time
            best = None
            for c in free[i:]:
                delay = secs[c] - t
                if delay > hi:
                    break
                if delay < lo or c in claimed:
                    continue
                score = _echo_match_score(by_frame[f], by_frame[c])
                rank  = (score, -abs(delay - 1.0))
                if score > 0 and (best is None or rank > best[0]):
                    best = (rank, c)
            if best is not None:
                claimed.add(best[1])
                rows = by_frame[best[1]].index
                df.loc[rows, "source"]    = ECHO_SPELL
                df.loc[rows, "is_echo"]   = True
                df.loc[rows, "damage_id"] = by_frame[f]["damage_id"].iloc[0]

    return df


# ---------------------------------------------------------------------------
# Spell source normalisation
# ---------------------------------------------------------------------------

def _normalise_spell_sources(df: pd.DataFrame, spell_list: list[dict]) -> pd.DataFrame:
    """Fuzzy-match OCR'd spell words to canonical spell words from spells.json.

    Exact matches pass through unchanged. Unrecognised spell words are matched
    against all known spell words (SequenceMatcher threshold 0.75). Rune and
    reflection sources are left untouched.
    """
    spell_words = {s["words"] for s in spell_list if s.get("words")}
    cache: dict[str, str] = {}

    def _normalise(source: str) -> str:
        if source in DAMAGE_RUNES or source in spell_words or source == REFLECT_SOURCE:
            return source
        if source in cache:
            return cache[source]
        best, best_score = source, 0.0
        for word in spell_words:
            score = SequenceMatcher(None, source, word).ratio()
            if score > best_score:
                best_score = score
                best = word
        result = best if best_score >= 0.75 else source
        cache[source] = result
        return result

    df = df.copy()
    mask = df["source"].notna()
    df.loc[mask, "source"] = df.loc[mask, "source"].apply(_normalise)
    return df


# ---------------------------------------------------------------------------
# Player modifier prompts
# ---------------------------------------------------------------------------

# Single-letter codes shown in prompts for element entry
ELEMENT_CODES: dict[str, str] = {
    "D": "death", "H": "holy", "F": "fire",
    "I": "ice",   "P": "physical", "N": "energy", "E": "earth",
}

_ELEM_CODE_DISPLAY = "[D]eath [H]oly [F]ire [I]ce [P]hysical e[N]ergy [E]arth"


def _parse_float(text: str, default: float | None = None) -> float | None:
    """Parse a float from user input, returning default on empty or failure."""
    text = text.strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _parse_element_bonuses(text: str) -> dict[str, float]:
    """Parse 'N:5 F:5' into {'energy': 5.0, 'fire': 5.0}."""
    result: dict[str, float] = {}
    for token in text.upper().split():
        if ":" not in token:
            continue
        code, _, val_str = token.partition(":")
        elem = ELEMENT_CODES.get(code)
        with contextlib.suppress(ValueError, TypeError):
            result[elem] = float(val_str)
    return result


def _parse_spell_bonuses(text: str) -> dict[str, float]:
    """Parse 'exevo gran mas vis:10 exori vis:5' into {spell: 10.0, ...}."""
    result: dict[str, float] = {}
    for token in text.strip().split("  "):      # double-space separates entries
        token = token.strip()
        if not token:
            continue
        # split on last colon so spell words with spaces work
        idx = token.rfind(":")
        if idx == -1:
            continue
        spell = token[:idx].strip().lower()
        with contextlib.suppress(ValueError):
            result[spell] = float(token[idx + 1:])
    return result


def _fmt_modifiers(mods: dict) -> str:
    """Return a compact human-readable summary of modifiers."""
    def _pct(val: float) -> str:
        return f"{(val - 1) * 100:g}%"

    lines = [
        f"  weapon_element:  {mods.get('weapon_element') or '(not set)'}",
        f"  crit_damage:     {_pct(mods['crit_damage'])}",
        f"  crit_chance:     {_pct(mods['crit_chance'])}",
        f"  bounty_talisman: {_pct(mods['bounty_talisman']) if mods.get('bounty_talisman') else '(not set)'}",
        f"  prey_damage:     {_pct(mods['prey_damage']) if mods.get('prey_damage') else '(not set)'}",
    ]
    r = mods.get("refined", {})
    def _fmt_elem(d: dict) -> str:
        if not d:
            return "(not set)"
        codes = {v: k for k, v in ELEMENT_CODES.items()}
        return " ".join(f"{codes.get(e, e)}:{v}" for e, v in d.items())

    lines += [
        "  refined:",
        f"    crit_chance_by_element:  {_fmt_elem(r.get('crit_chance_by_element', {}))}",
        f"    crit_damage_by_element:  {_fmt_elem(r.get('crit_damage_by_element', {}))}",
        f"    crit_chance_all_runes:   {r.get('crit_chance_all_runes', '(not set)')}",
        f"    crit_damage_all_runes:   {r.get('crit_damage_all_runes', '(not set)')}",
        f"    crit_chance_by_spell:    {r.get('crit_chance_by_spell') or '(not set)'}",
        f"    crit_damage_by_spell:    {r.get('crit_damage_by_spell') or '(not set)'}",
    ]
    return "\n".join(lines)


def _collect_modifiers(existing: dict | None = None) -> dict:
    """Interactively prompt for damage modifiers. Uses existing values as defaults."""
    e = existing or {}
    r = e.get("refined", {})

    def _ask(prompt: str, default: float | None) -> float | None:
        pct_default = f"{(default - 1) * 100:g}" if default is not None else "skip"
        raw = input(f"  {prompt} (%) [{pct_default}]: ").strip()
        pct = _parse_float(raw, (default - 1) * 100 if default is not None else None)
        return pct / 100 + 1 if pct is not None else None

    def _ask_element(prompt: str, current: str | None) -> str | None:
        codes = {v: k for k, v in ELEMENT_CODES.items()}
        shown = codes.get(current, current) if current else "skip"
        raw = input(f"  {prompt} [{_ELEM_CODE_DISPLAY}] [{shown}]: ").strip().upper()
        return ELEMENT_CODES.get(raw, current if not raw else None)

    print("\n=== Basic modifiers ===")
    weapon_element  = _ask_element("Weapon element",        e.get("weapon_element"))
    crit_damage     = _ask("Critical damage bonus",  e.get("crit_damage",    1.5))
    crit_chance     = _ask("Critical chance bonus",  e.get("crit_chance",    1.1))
    bounty_talisman = _ask("Bounty talisman bonus",  e.get("bounty_talisman"))
    prey_damage     = _ask("Prey damage bonus",      e.get("prey_damage",    1.25))

    print(f"\n=== Refined modifiers (% bonus over base, {_ELEM_CODE_DISPLAY}) ===")
    ans = input("  Set refined modifiers? [y/N]: ").strip().lower()

    refined: dict = {}
    if ans == "y":
        def _ask_elem(prompt: str, key: str) -> dict[str, float]:
            prev = r.get(key, {})
            shown = _fmt_modifiers({"crit_damage": 0, "crit_chance": 0,
                                    "bounty_talisman": None, "prey_damage": 0,
                                    "refined": {key: prev}}).split(f"{key}:")[1].strip() if prev else "skip"
            # simpler display
            codes = {v: k for k, v in ELEMENT_CODES.items()}
            shown = " ".join(f"{codes.get(e,e)}:{v}" for e, v in prev.items()) if prev else "skip"
            raw = input(f"    {prompt} (e.g. N:5 F:5) [{shown}]: ").strip()
            return _parse_element_bonuses(raw) if raw else prev

        def _ask_pct(prompt: str, key: str) -> float | None:
            prev = r.get(key)
            shown = str(prev) if prev is not None else "skip"
            raw = input(f"    {prompt} (%) [{shown}]: ").strip()
            return _parse_float(raw, prev)

        def _ask_spell(prompt: str, key: str) -> dict[str, float]:
            prev = r.get(key, {})
            shown = "  ".join(f"{s}:{v}" for s, v in prev.items()) if prev else "skip"
            raw = input(f"    {prompt} (e.g. exevo gran mas vis:10) [{shown}]: ").strip()
            return _parse_spell_bonuses(raw) if raw else prev

        refined = {
            "crit_chance_by_element": _ask_elem("Crit chance by element",  "crit_chance_by_element"),
            "crit_damage_by_element": _ask_elem("Crit damage by element",  "crit_damage_by_element"),
            "crit_chance_all_runes":  _ask_pct( "Crit chance all runes",   "crit_chance_all_runes"),
            "crit_damage_all_runes":  _ask_pct( "Crit damage all runes",   "crit_damage_all_runes"),
            "crit_chance_by_spell":   _ask_spell("Crit chance by spell",   "crit_chance_by_spell"),
            "crit_damage_by_spell":   _ask_spell("Crit damage by spell",   "crit_damage_by_spell"),
        }
    else:
        refined = r  # keep existing refined if user skipped

    return {
        "weapon_element":  weapon_element,
        "crit_damage":     crit_damage,
        "crit_chance":     crit_chance,
        "bounty_talisman": bounty_talisman,
        "prey_damage":     prey_damage,
        "refined":         refined,
    }


def _load_or_prompt_modifiers(output_dir: Path, non_interactive: bool = False) -> dict:
    """Load modifiers from modifiers.json, or prompt if missing.

    On re-runs, prints existing values and asks if anything needs changing.
    """
    path = output_dir / "modifiers.json"

    if path.exists():
        with open(path) as f:
            saved = json.load(f)
        print("\nSaved modifiers:")
        print(_fmt_modifiers(saved))
        if non_interactive:
            return saved
        ans = input("\nModify anything? [y/N]: ").strip().lower()
        if ans != "y":
            return saved
        mods = _collect_modifiers(saved)
    elif non_interactive:
        print(json.dumps({"WEBUI_INPUT_NEEDED": "modifiers"}))
        sys.exit(2)
    else:
        mods = _collect_modifiers()

    with open(path, "w") as f:
        json.dump(mods, f, indent=2)
    return mods


# ---------------------------------------------------------------------------
# Creature resistances + true damage
# ---------------------------------------------------------------------------

def _fetch_resistances(creatures: set[str]) -> dict[str, dict[str, float]]:
    """Fetch elemental resistances for all creatures from TibiaWiki."""
    from tibiai.core.tibiawiki import fetch_creature_resistance

    print(f"Fetching resistances for {len(creatures)} creature(s) from TibiaWiki...")
    result = {}
    for name in sorted(creatures):
        result[name] = fetch_creature_resistance(name)
        print(f"  {name}: {result[name]}")
    return result


def _effective_crit_damage(source: str | None, element: str | None, mods: dict) -> float:
    """Return the effective crit damage multiplier for this hit.

    Refined bonuses are additive to the base (e.g. base 50% + 10% rune bonus = 1.6).
    All applicable bonuses stack: per-spell/all-runes + per-element both apply.
    Crit × prey × bounty are then multiplied together in _add_true_damage.
    """
    base    = mods.get("crit_damage", 1.5)
    refined = mods.get("refined", {})
    total_bonus = 0.0

    if source:
        if source not in DAMAGE_RUNES:
            b = refined.get("crit_damage_by_spell", {}).get(source)
        else:
            b = refined.get("crit_damage_all_runes")
        if b is not None:
            total_bonus += b / 100

    if element:
        b = refined.get("crit_damage_by_element", {}).get(element)
        if b is not None:
            total_bonus += b / 100

    return base + total_bonus


def _element_map(spell_list: list[dict]) -> dict[str, str]:
    """source → element, over runes, spells and reflection."""
    elem_map: dict[str, str] = dict(RUNE_ELEMENT)
    elem_map[REFLECT_SOURCE] = REFLECT_ELEMENT
    for s in spell_list:
        if s.get("words") and s.get("element"):
            elem_map[s["words"]] = s["element"].lower()
    return elem_map


def _add_true_damage(
    df: pd.DataFrame,
    resistances: dict[str, dict[str, float]],
    spell_list: list[dict],
    mods: dict,
) -> pd.DataFrame:
    """Add a 'true_damage' column corrected for resistance, crits, prey and bounty.

    true_damage = amount / (eff_resistance * crit_mult * prey_mult * bounty_mult)
    Rows without a known source element or creature resistance are left as NaN.
    """
    elem_map = _element_map(spell_list)

    prey_mult    = mods.get("prey_damage", 1.25)
    bounty_mult  = mods.get("bounty_talisman")

    true_dmg = []
    for _, row in df.iterrows():
        if row["kill"]:
            true_dmg.append(float("nan"))
            continue

        source = row["source"]
        source = None if (not source or isinstance(source, float)) else source

        element = elem_map.get(source) if source else mods.get("weapon_element")
        if not element:
            true_dmg.append(float("nan"))
            continue

        base_resist = resistances.get(row["creature"], {}).get(element)
        if base_resist is None:
            true_dmg.append(float("nan"))
            continue

        divisor = base_resist + (EXPOSE_WEAKNESS_BONUS if row["is_exposed"] else 0.0)

        if row["critical"]:
            divisor *= _effective_crit_damage(source, element, mods)
        if row["is_prey"]:
            divisor *= prey_mult
        if row["is_bounty"] and bounty_mult is not None:
            divisor *= bounty_mult

        true_dmg.append(row["amount"] / divisor if divisor > 0 else float("nan"))

    df = df.copy()
    df["true_damage"] = true_dmg
    return df


def _add_elem_corrected_damage(
    df: pd.DataFrame,
    resistances: dict[str, dict[str, float]],
    spell_list: list[dict],
    mods: dict,
) -> pd.DataFrame:
    """Add 'amount_elem_corrected' = amount / creature_resistance_to_spell_element.

    Strips only the creature's elemental resistance/weakness from the raw hit,
    preserving crit / prey / bounty / expose variance. NaN for kill hits, charm
    proc rows, and any row where element or resistance can't be resolved.
    """
    elem_map = _element_map(spell_list)

    warned: set[str] = set()
    corrected: list[float] = []
    for _, row in df.iterrows():
        if row["kill"]:
            corrected.append(float("nan"))
            continue
        if isinstance(row["charms"], str):
            corrected.append(float("nan"))
            continue

        source = row["source"]
        source = None if (not source or isinstance(source, float)) else source

        element = elem_map.get(source) if source else mods.get("weapon_element")
        if not element:
            if source is not None and source not in warned:
                warned.add(source)
                print(f"[warn] spell '{source}' has no element — excluded from elemental correction")
            corrected.append(float("nan"))
            continue

        base_resist = resistances.get(row["creature"], {}).get(element)
        if base_resist is None or base_resist <= 0:
            corrected.append(float("nan"))
            continue

        corrected.append(row["amount"] / base_resist)

    df = df.copy()
    df["amount_elem_corrected"] = corrected
    return df


# ---------------------------------------------------------------------------
# Player normalisation
# ---------------------------------------------------------------------------

def _normalise_players(df: pd.DataFrame, min_hits: int = 500) -> pd.DataFrame:
    """Merge OCR variants of the same player name; drop low-activity players.

    Canonical name = most frequent variant in each fuzzy group (threshold 0.75).
    Players with fewer than min_hits total hits are mapped to None (except 'you').
    """
    counts = df["player"].value_counts()
    names  = list(counts.index)

    groups:  dict[str, list[str]] = {}
    mapping: dict[str, str]       = {}

    for name in names:
        best, best_score = None, 0.0
        for canonical in groups:
            score = SequenceMatcher(None, name, canonical).ratio()
            if score > best_score:
                best_score = score
                best = canonical
        if best and best_score >= 0.75:
            groups[best].append(name)
            mapping[name] = best
        else:
            groups[name] = [name]
            mapping[name] = name

    for canonical, members in groups.items():
        if canonical == "you":
            continue
        total = sum(counts.get(m, 0) for m in members)
        if total < min_hits:
            for m in members:
                mapping[m] = None  # type: ignore[assignment]

    out = df.copy()
    out["player"] = out["player"].map(mapping)
    return out


# ---------------------------------------------------------------------------
# Summon filtering
# ---------------------------------------------------------------------------

def _load_or_prompt_summons(output_dir: Path, creatures: list[str], non_interactive: bool = False) -> list[str]:
    """Load summons.json or interactively ask the user which creatures are summons."""
    path = output_dir / "summons.json"
    if path.exists():
        with open(path) as f:
            result = json.load(f)
        if result:
            print(f"Summons (from cache): {result}")
        return result

    if non_interactive:
        print(json.dumps({"WEBUI_INPUT_NEEDED": "summons", "creatures": creatures}))
        sys.exit(2)

    summons = []
    print("\nCreature summon classification (summons will be excluded entirely).")
    print("  Enter / n → not a summon")
    print("  y         → summon (exclude)\n")
    for creature in creatures:
        while True:
            answer = input(f"  Is '{creature}' a summon? [y/N] ").strip().lower()
            if answer in ("", "n", "no"):
                break
            elif answer in ("y", "yes"):
                summons.append(creature)
                break
            else:
                print("    Please enter 'y' or 'n'")
    with open(path, "w") as f:
        json.dump(summons, f, indent=2)
    print(f"  Saved → {path}")
    return summons


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Build damage summary table")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default: output/<video_name>/)")
    parser.add_argument("--min-damage", type=int, default=MIN_DAMAGE,
                        help=f"Drop hits at or below this amount (default: {MIN_DAMAGE}). Set to 0 to include all hits.")
    parser.add_argument("--min-hits", type=int, default=500,
                        help="Minimum hits for a player to be included (default: 500). "
                             "Lower this for short test sessions.")
    parser.add_argument("--non-interactive", action="store_true",
                        help="Exit with code 2 + JSON sentinel instead of prompting")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else output_dir_for(video_name)

    battle_path = output_dir / "battle_log.json"
    spell_path  = output_dir / "spell_log.json"
    spells_path = SPELLS_JSON

    with open(battle_path) as f:
        entries = json.load(f)

    spell_entries = []
    if spell_path.exists():
        with open(spell_path) as f:
            spell_entries = json.load(f)

    spell_list = []
    if spells_path.exists():
        with open(spells_path) as f:
            spell_list = json.load(f)

    # Build table
    df = build_damage_table(entries, min_damage=args.min_damage)
    if df.empty:
        print("No damage entries found.")
        return

    # Frame skips: full scrolls, where the log may have outrun the window.
    skipped = load_skipped_frames(output_dir)
    df = _flag_skipped_frames(df, skipped)
    if skipped:
        hit = sorted(skipped & set(df["frame"].unique()))
        print(f"\nFrame skips: {len(skipped)} full scrolls in the server log, "
              f"{len(hit)} of them carrying damage")
        for fr in hit:
            sub = df[df["frame"] == fr]
            print(f"  frame {fr:7d}  t={sub['timestamp'].iloc[0]:>9}  "
                  f"{len(sub):3d} hits  {int(sub['amount'].sum()):8d} damage")
        print("  (a full scroll may have lost lines, so these are lower bounds)")

    # Spell attribution
    before = int(df["source"].isna().sum())
    df = _assign_spell_sources(df, spell_entries)
    after  = int(df["source"].isna().sum())
    print(f"Spell attribution: {before - after} assigned, {after} still unassigned")

    # Normalise OCR'd spell words to canonical names from spells.json. Runs
    # before the echo pass, which matches on the canonical words, and before the
    # "(unknown)" fill, which is not a spell and has no business in the matcher.
    if spell_list:
        df = _normalise_spell_sources(df, spell_list)

    # Death Echo's delayed second strike, which has no cast line of its own
    df = _assign_echo_second_hits(df)
    echo = df["is_echo"]
    print(f"Death Echo: {int(echo.sum())} second-strike hits over "
          f"{df.loc[echo, 'frame'].nunique()} casts, "
          f"{int(df['source'].isna().sum())} still unassigned")

    # For non-you players, damage still unattributed after spell matching is
    # invisible in the logs (runes/melee are not shown for other players), so
    # fall back to "(unknown)" to keep those hits in sourced-hit filters.
    # (Must run AFTER spell attribution, or it would mask their spell casts.)
    other_mask = (df["player"] != "you") & df["source"].isna()
    df.loc[other_mask, "source"] = "(unknown)"

    # Player normalisation
    df = _normalise_players(df, min_hits=args.min_hits)
    df = df[df["player"].notna()].reset_index(drop=True)

    # Summon filtering
    all_creatures = sorted(df["creature"].dropna().unique())
    summons = _load_or_prompt_summons(output_dir, all_creatures, non_interactive=args.non_interactive)
    if summons:
        before = len(df)
        df = df[~df["creature"].isin(summons)].reset_index(drop=True)
        print(f"Removed {before - len(df)} rows for summons: {summons}")

    # Player modifiers
    mods = _load_or_prompt_modifiers(output_dir, non_interactive=args.non_interactive)

    # Creature resistances + true damage
    creatures = set(df["creature"].dropna().unique())
    resistances = _fetch_resistances(creatures)
    df = _add_true_damage(df, resistances, spell_list, mods)
    df = _add_elem_corrected_damage(df, resistances, spell_list, mods)

    # Summary
    n_ids = df["damage_id"].nunique()
    print(f"\n{len(df)} hits across {n_ids} damage events")
    print("\nHits by player:")
    for player, count in df["player"].value_counts().items():
        print(f"  {player}: {count}")
    print("\nHits by creature:")
    for creature, count in df["creature"].value_counts().items():
        print(f"  {creature}: {count}")

    out_path = output_dir / "damage.csv"
    df.to_csv(out_path, index=False)
    print(f"\nSaved → {out_path}")

    from tibiai.core import db
    n = db.ingest_damage(video_name, df)
    print(f"Ingested {n} damage rows into {db.DB_PATH}")

    heals = build_healing_table(entries, exclude=summons)
    heals.to_csv(output_dir / "healing.csv", index=False)
    n = db.ingest_healing(video_name, heals)
    print(f"Ingested {n} creature self-heal rows")

    drains = build_mana_drain_table(entries, exclude=summons)
    drains.to_csv(output_dir / "mana_drain.csv", index=False)
    n = db.ingest_mana_drain(video_name, drains)
    print(f"Ingested {n} mana-drain rows")


if __name__ == "__main__":
    main()
