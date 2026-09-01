"""
Message templates for Tibia server log lines.

Regex-based exact matching. Each template maps a compiled regex to a message
type. Named capture groups become fields in the returned dict.

Bonus suffixes in parentheses — e.g. (active prey bonus) — are stripped before
matching and returned separately in the 'bonus' field.

Usage:
    from tibiai.core.templates import match_line
    result = match_line("00:31:07 A demon outcast loses 42 hitpoints due to your attack.")
    # -> {"type": "damage_dealt", "game_time": "00:31:07", "creature": "demon outcast",
    #     "amount": 42, "critical": False, "bonus": None, ...}
"""

import re

# ---------------------------------------------------------------------------
# Stage 2: vocabulary-guided OCR normalization
# ---------------------------------------------------------------------------

# All fixed keywords from template patterns (both capitalizations as needed)
_VOCAB: frozenset[str] = frozenset({
    "A", "An", "You", "Using",
    "loses", "lose", "healed", "heal", "gained", "advanced", "poisoned",
    "hitpoints", "hitpoint", "mana", "experience", "points",
    "due", "to", "your", "attack", "critical", "an", "by", "a",
    "yourself", "for", "were", "itself", "himself", "herself",
    "one", "of", "from", "Level", "was",
})


def _levenshtein(a: str, b: str) -> int:
    """Standard DP Levenshtein distance."""
    m, n = len(a), len(b)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev, dp[0] = dp[0], i
        for j in range(1, n + 1):
            temp = dp[j]
            dp[j] = prev if a[i - 1] == b[j - 1] else 1 + min(prev, dp[j], dp[j - 1])
            prev = temp
    return dp[n]


def _closest_vocab(s: str, max_dist: int = 1) -> str | None:
    """Return the closest vocab word within max_dist (Levenshtein), or None.

    On ties, prefers the longer word (more specific match, e.g. 'your' over 'for').
    """
    if s in _VOCAB:
        return s
    best_word, best_dist, best_len = None, max_dist + 1, 0
    for w in _VOCAB:
        if abs(len(w) - len(s)) <= max_dist:
            d = _levenshtein(s.lower(), w.lower())
            if d < best_dist or (d == best_dist and len(w) > best_len):
                best_dist, best_word, best_len = d, w, len(w)
    return best_word if best_dist <= max_dist else None


_PUNCT_RE = re.compile(r'^([A-Za-z\']*)([^A-Za-z\']*)$')


def _split_punct(tok: str) -> tuple[str, str]:
    """Split a token into (alphabetic core, trailing punctuation)."""
    m = _PUNCT_RE.match(tok)
    return (m.group(1), m.group(2)) if m else (tok, "")


def _normalize_body(body: str) -> str:
    """Stage 2 normalization: structural fixes + vocabulary-guided token repair.

    Structural fixes:
      - Orphaned closing paren with no matching open
      - Truncated bonus clause (open paren with no close)
      - Double-dot instead of ellipsis  (.. → ...)
      - Trailing comma instead of period

    Token repair (edit distance ≤ 1 against _VOCAB):
      - Skips tokens already in _VOCAB (they are correct)
      - Merges adjacent tokens when BOTH are out-of-vocab (handles space-insertion
        OCR errors, e.g. "att ck" → "attck" → "attack")
      - Falls back to fixing individual tokens
        (e.g. "heale" → "healed", "himsel" → "himself")
      - Trailing punctuation is stripped before lookup and reattached after
    """
    # Structural fixes
    if body.endswith(")") and "(" not in body:
        body = body[:-1].rstrip()
    # Strip trailing bonus-fragment words left after orphaned ) removal
    # e.g. "... hitpoints. Weakness" → "... hitpoints."
    body = re.sub(r'\.\s+\w[\w\s]*$', '.', body)
    body = re.sub(r'\s+\([^)]*$', '', body)
    body = re.sub(r'\.\.(?!\.)', '...', body)
    # "potions. ." → "potions..." (OCR split ellipsis into `. .`)
    body = re.sub(r'\.\s+\.$', '...', body)
    if body.endswith(","):
        body = body[:-1] + "."
    # "due to you attack" → "due to your attack" (OCR drops trailing 'r')
    body = re.sub(r'(?<=due to )you\b', 'your', body)

    # Token-level repair
    tokens = [t for t in body.split(' ') if t]
    result: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        core, suffix = _split_punct(tok)

        if not core:
            result.append(tok)
            i += 1
            continue

        # Only attempt merge/fix if this token is not already a valid vocab word
        if core not in _VOCAB:
            # Try merging with next token — but only if next is also out-of-vocab
            if i + 1 < len(tokens):
                nxt_core, nxt_suffix = _split_punct(tokens[i + 1])
                if nxt_core and nxt_core not in _VOCAB:
                    merged_core = core + nxt_core
                    fixed = _closest_vocab(merged_core)
                    if fixed is not None:
                        result.append(fixed + nxt_suffix)
                        i += 2
                        continue

            # Fix the individual token
            fixed = _closest_vocab(core)
            if fixed is not None and fixed != core:
                tok = fixed + suffix

        result.append(tok)
        i += 1

    out = ' '.join(result)
    # Collapse space before trailing period (e.g. "attack ." → "attack.")
    out = re.sub(r'\s+\.$', '.', out)
    return out


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

_TS_RE = re.compile(r'^(\d{1,2}:\d{2}(?::\d{2})?)\s+(.+)$', re.DOTALL)


_SPLIT_SECS_RE = re.compile(r'^(\d{1,2}:\d{2}):\s+(\d{1,2})\s')


def _parse_timestamp(text: str) -> tuple[str, str] | None:
    """Split 'HH:MM[:SS] body' into (normalised_timestamp, body), or None."""
    # Recover space-split seconds before main parse: "01:06: 3 body" → "01:06:03 body"
    text = _SPLIT_SECS_RE.sub(lambda m: f"{m.group(1)}:{m.group(2).zfill(2)} ", text)
    m = _TS_RE.match(text)
    if not m:
        return None
    ts, body = m.group(1), m.group(2).strip()

    # Recover orphaned seconds: "23:12 09 A lion..." -> "23:12:09 A lion..."
    if len(ts) <= 5:
        sec = re.match(r'^(\d{2})\s(.+)$', body, re.DOTALL)
        if sec and int(sec.group(1)) <= 59:
            ts += ':' + sec.group(1)
            body = sec.group(2)

    # Zero-pad single-digit hour: "8:11" -> "08:11"
    if len(ts.split(':')[0]) == 1:
        ts = '0' + ts

    return ts, body


# ---------------------------------------------------------------------------
# Bonus suffix stripping
# ---------------------------------------------------------------------------

# Matches a trailing parenthesised clause, e.g.:
#   (active prey bonus)
#   (increased damage by Expose Weakness)
#   (active prey bonus, increased damage by Expose Weakness)
#   (-10% damage reduction by Sap Strength)
_BONUS_RE = re.compile(r'\s*(\([^)]+\))(\.?)\s*$')


def _strip_bonus(body: str) -> tuple[str, str | None]:
    """Remove trailing (bonus) from body. Returns (clean_body, bonus_or_None).

    Handles both:
      "... your attack. (active prey bonus)"   -> "... your attack."
      "... experience points (active prey bonus)." -> "... experience points."
    """
    m = _BONUS_RE.search(body)
    if m:
        clean = body[:m.start()]
        if not clean.endswith('.'):
            clean += '.'
        return clean, m.group(1)
    return body, None


# ---------------------------------------------------------------------------
# Template definitions
# ---------------------------------------------------------------------------
#
# Each entry: (type_name, regex, extra_fields)
#   type_name   – string key for the 'type' field in the result
#   regex       – compiled pattern; named groups become fields
#   extra_fields – dict merged into the result (e.g. {"critical": True})
#
# Integer fields (amount, count, from_level, to_level) are cast to int.
# Templates are tried in order; first match wins.
#
# Key disambiguation rules:
#   - "You lose …"              → affects you  (damage_taken*)
#   - "You gained …"            → affects you  (mana_gained / experience_gained)
#   - "An? [lowercase] loses …" → creature is the target (damage_dealt*)
#   - "… attack by An? [lower]" → creature is the attacker, named entity is target
#   - "… attack by [UPPER]"     → named player is the attacker
# ---------------------------------------------------------------------------

_INT_FIELDS = {"amount", "count", "from_level", "to_level", "level"}

_TEMPLATES: list[tuple[str, re.Pattern, dict]] = [

    # ── Damage dealt by YOU ───────────────────────────────────────────────

    # "A frazzlemaw loses 42 hitpoints due to your attack."
    ("damage_dealt",
     re.compile(r'^A(?:n)? (?P<creature>.+?) loses (?P<amount>\d+) hitpoints? due to your attack\.$'),
     {"critical": False}),

    # "A frazzlemaw loses 42 hitpoints due to your critical attack."
    ("damage_dealt",
     re.compile(r'^A(?:n)? (?P<creature>.+?) loses (?P<amount>\d+) hitpoints? due to your critical attack\.$'),
     {"critical": True}),

    # ── Damage dealt by a PARTY MEMBER ───────────────────────────────────
    # Creature starts lowercase after article; player starts uppercase (no article).

    # "A demon outcast loses 812 hitpoints due to an attack by The Trooper."
    ("damage_dealt_by_player",
     re.compile(r'^A(?:n)? (?P<creature>[a-z].+?) loses (?P<amount>\d+) hitpoints? due to an attack by (?P<player>[A-Z].+?)\.$'),
     {"critical": False}),

    # "A demon outcast loses 812 hitpoints due to a critical attack by The Trooper."
    ("damage_dealt_by_player",
     re.compile(r'^A(?:n)? (?P<creature>[a-z].+?) loses (?P<amount>\d+) hitpoints? due to a critical attack by (?P<player>[A-Z].+?)\.$'),
     {"critical": True}),

    # ── Damage taken by YOU ───────────────────────────────────────────────

    # "You lose 21 hitpoints due to an attack by a choking fear."
    ("damage_taken",
     re.compile(r'^You lose (?P<amount>\d+) hitpoints? due to an attack by a(?:n)? (?P<creature>.+?)\.$'),
     {}),

    # "You lose 30 hitpoints."
    ("damage_taken_no_source",
     re.compile(r'^You lose (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # ── Damage taken by a PARTY MEMBER ───────────────────────────────────
    # "… attack by a/an [lowercase creature]" → creature hit the named player.

    # "The Trooper loses 63 hitpoints due to an attack by a demon outcast."
    ("damage_taken_by_player",
     re.compile(r'^(?P<player>.+?) loses (?P<amount>\d+) hitpoints? due to an attack by a(?:n)? (?P<creature>[a-z].+?)\.$'),
     {}),

    # "The Trooper loses 20 hitpoints."  (entity type needs resolution elsewhere)
    ("entity_damage_no_source",
     re.compile(r'^(?P<entity>.+?) loses (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # ── Mana ──────────────────────────────────────────────────────────────

    # "You lose 15 mana due to an attack by a demon outcast."
    ("mana_drain",
     re.compile(r'^You lose (?P<amount>\d+) mana due to an attack by a(?:n)? (?P<creature>.+?)\.$'),
     {}),

    # "You lose 15 mana."
    ("mana_loss",
     re.compile(r'^You lose (?P<amount>\d+) mana\.$'),
     {}),

    # "The Trooper loses 478 mana due to an attack by a hand of cursed fate."
    ("player_mana_drain",
     re.compile(r'^(?P<player>.+?) loses (?P<amount>\d+) mana due to an attack by a(?:n)? (?P<creature>[a-z].+?)\.$'),
     {}),

    # ── Healing ───────────────────────────────────────────────────────────

    # "You healed yourself for 150 hitpoints."
    ("self_heal",
     re.compile(r'^You healed yourself for (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # "You were healed for 150 hitpoints."
    ("passive_heal",
     re.compile(r'^You were healed for (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # "You heal The Trooper for 150 hitpoints."
    ("heal_other",
     re.compile(r'^You heal (?P<player>.+?) for (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # "The Trooper healed himself for 386 hitpoints."
    ("player_self_heal",
     re.compile(r'^(?P<player>.+?) healed h(?:im|er)self for (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # "The Trooper was healed for 40 hitpoints."
    ("player_passive_heal",
     re.compile(r'^(?P<player>.+?) was healed for (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # "A demon outcast healed itself for 210 hitpoints."
    ("creature_heal",
     re.compile(r'^A(?:n)? (?P<creature>.+?) healed itself for (?P<amount>\d+) hitpoints?\.$'),
     {}),

    # ── Experience ────────────────────────────────────────────────────────

    # "You gained 1000 experience points."
    ("experience_gained",
     re.compile(r'^You gained (?P<amount>\d+) experience points\.$'),
     {}),

    # "The Trooper gained 1000 experience points."
    ("player_experience",
     re.compile(r'^(?P<player>.+?) gained (?P<amount>\d+) experience points\.$'),
     {}),

    # ── Mana gained ───────────────────────────────────────────────────────

    # "You gained 200 mana."  — must come after experience_gained (different ending)
    ("mana_gained",
     re.compile(r'^You gained (?P<amount>\d+) mana\.$'),
     {}),

    # ── Item use ──────────────────────────────────────────────────────────

    # "Using one of 40 brown mushrooms..."
    ("item_use",
     re.compile(r'^Using one of (?P<count>\d+) (?P<item>.+?)\.{1,3}$'),
     {}),

    # ── Loot ──────────────────────────────────────────────────────────────

    # "Loot of an iks yapunac: 47 gold coins, a giant shimmering pearl."
    # "Loot of a mitmah seer: nothing."
    ("loot",
     re.compile(r'^Loot of an? (?P<creature>[^:]+): (?P<items>.+)\.$'),
     {}),

    # ── Status / events ───────────────────────────────────────────────────

    ("poisoned",
     re.compile(r'^You are poisoned\.$'),
     {}),

    ("level_up",
     re.compile(r'^You advanced from Level (?P<from_level>\d+) to Level (?P<to_level>\d+)\.$'),
     {}),

    # ── Local chat spell casts ─────────────────────────────────────────────

    # "The Trooper [529]: exori gran"
    ("spell_cast",
     re.compile(r'^(?P<player>.+?) \[(?P<level>\d+)\]: (?P<spell>.+?)\.$'),
     {}),
]


# ---------------------------------------------------------------------------
# match_line
# ---------------------------------------------------------------------------

def match_line(raw_text: str) -> dict | None:
    """Try to match a raw log line against known templates.

    Returns a dict with at minimum:
        type, raw, game_time, bonus
    Plus any named capture groups (amount as int, creature, player, etc.)
    Returns None if the line has no valid timestamp or matches no template.
    """
    parsed = _parse_timestamp(raw_text.strip())
    if parsed is None:
        return None
    game_time, body = parsed

    # Normalise common OCR artifacts
    body = body.replace('{', '(').replace('}', ')')

    # Ensure body ends with a period (OCR sometimes reads it as a comma)
    if body.endswith(','):
        body = body[:-1]
    if not body.endswith('.'):
        body += '.'

    # Close unclosed bonus paren (OCR sometimes misses the closing ')')
    if body.count('(') > body.count(')'):
        body = body[:-1] + ').'

    # Strip trailing bonus suffix before matching
    clean_body, bonus = _strip_bonus(body)

    def _try_match(b: str) -> dict | None:
        for type_name, pattern, extra in _TEMPLATES:
            m = pattern.match(b)
            if m:
                fields = m.groupdict()
                for key in _INT_FIELDS:
                    if key in fields:
                        fields[key] = int(fields[key])
                return {
                    "type": type_name,
                    "raw": raw_text,
                    "game_time": game_time,
                    "bonus": bonus,
                    **extra,
                    **fields,
                }
        return None

    # Stage 1: exact match
    result = _try_match(clean_body)
    if result:
        return result

    # Stage 2: normalize OCR artifacts and retry
    norm_body = _normalize_body(clean_body)
    if norm_body != clean_body:
        norm_body, bonus2 = _strip_bonus(norm_body)
        result = _try_match(norm_body)
        if result:
            if bonus is None and bonus2 is not None:
                result["bonus"] = bonus2
            return result

    return None
