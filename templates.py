"""
Message templates for Tibia server log lines.

Each template is a sequence of fixed anchors and variable slots.
Matching works left-to-right: for each fixed anchor, we find the best
fuzzy match in a reasonable window ahead, then extract the variable
text between anchors.
"""

import re
from difflib import SequenceMatcher


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


# Template definitions: list of segments.
# ("fixed", "text")        -> known text (fuzzy matched, replaced with correct version)
# ("var", "name", "number") -> variable: extract digits
# ("var", "name", "text")   -> variable: extract text
# ("var", "name", "flag")   -> variable: optional text (True if present)

TEMPLATES = [
    # --- Damage taken (you, with source) --- [fixed "You" anchor first]
    ("damage_taken", [
        ("fixed", "You lose "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints due to an attack by a "),
        ("var", "creature", "text"),
        ("fixed", "."),
    ]),
    # --- Damage taken (you, no source) ---
    ("damage_taken_no_source", [
        ("fixed", "You lose "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Mana drain (you) ---
    ("mana_drain", [
        ("fixed", "You lose "),
        ("var", "amount", "number"),
        ("fixed", " mana due to an attack by a "),
        ("var", "creature", "text"),
        ("fixed", "."),
    ]),
    # --- Mana loss (you, no source) ---
    ("mana_loss", [
        ("fixed", "You lose "),
        ("var", "amount", "number"),
        ("fixed", " mana."),
    ]),
    # --- Damage dealt (you) ---
    ("damage_dealt", [
        ("var", "creature", "text"),
        ("fixed", " loses "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints due to your "),
        ("var", "critical", "flag"),
        ("fixed", "attack."),
    ]),
    # --- Third-party damage (creature<->player, ambiguous direction) ---
    # Both "X loses N hitpoints due to an attack by Y" patterns match this.
    # Entity resolution in postprocess determines which is player vs creature.
    ("third_party_damage", [
        ("var", "target", "text"),
        ("fixed", " loses "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints due to a"),
        ("var", "critical", "flag"),
        ("fixed", "n attack by "),
        ("var", "source", "text"),
        ("fixed", "."),
    ]),
    # --- Damage taken/dealt (other, no source) ---
    ("third_party_damage_no_source", [
        ("var", "entity", "text"),
        ("fixed", " loses "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Mana drain (other entity) ---
    ("third_party_mana_drain", [
        ("var", "target", "text"),
        ("fixed", " loses "),
        ("var", "amount", "number"),
        ("fixed", " mana due to an attack by a "),
        ("var", "source", "text"),
        ("fixed", "."),
    ]),
    # --- Self heal (you) ---
    ("self_heal", [
        ("fixed", "You healed yourself for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Self heal (other entity) ---
    ("third_party_self_heal", [
        ("var", "entity", "text"),
        ("fixed", " healed himself for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Passive heal (you) ---
    ("passive_heal", [
        ("fixed", "You were healed for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Passive heal (other entity) ---
    ("third_party_passive_heal", [
        ("var", "entity", "text"),
        ("fixed", " was healed for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Heal other player ---
    ("heal_other", [
        ("fixed", "You heal "),
        ("var", "player", "text"),
        ("fixed", " for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Creature self-heal ---
    ("creature_heal", [
        ("fixed", "A"),
        ("var", "creature", "text"),
        ("fixed", " healed itself for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    # --- Mana gained ---
    ("mana_gained", [
        ("fixed", "You gained "),
        ("var", "amount", "number"),
        ("fixed", " mana."),
    ]),
    # --- Experience gained (you) ---
    ("experience_gained", [
        ("fixed", "You gained "),
        ("var", "amount", "number"),
        ("fixed", " experience points."),
    ]),
    # --- Experience gained (other entity) ---
    ("third_party_experience", [
        ("var", "entity", "text"),
        ("fixed", " gained "),
        ("var", "amount", "number"),
        ("fixed", " experience points."),
    ]),
    # --- Level up ---
    ("level_up", [
        ("fixed", "You advanced from Level "),
        ("var", "from_level", "number"),
        ("fixed", " to Level "),
        ("var", "to_level", "number"),
        ("fixed", "."),
    ]),
    # --- Poisoned ---
    ("poisoned", [
        ("fixed", "You are poisoned."),
    ]),
    # --- Item use ---
    ("item_use", [
        ("fixed", "Using one of "),
        ("var", "count", "number"),
        ("fixed", " "),
        ("var", "item", "text"),
        ("fixed", "..."),
    ]),
    # --- Loot ---
    ("loot", [
        ("fixed", "Loot of a "),
        ("var", "creature", "text"),
        ("fixed", ": "),
        ("var", "items", "text"),
        ("fixed", "."),
    ]),
]


def _build_keywords(segments: list) -> list[str]:
    """Extract lowercase keywords from fixed segments for quick pre-filtering."""
    keywords = []
    for seg in segments:
        if seg[0] == "fixed":
            # Pick the longest word from each anchor as a keyword
            words = seg[1].strip().split()
            if words:
                kw = max(words, key=len).lower().rstrip(".,")
                # Skip very short keywords — too prone to OCR corruption
                if len(kw) <= 3:
                    continue
                # Use stem to handle singular/plural (e.g. hitpoint/hitpoints)
                if kw.endswith("s") and len(kw) > 4:
                    kw = kw[:-1]
                keywords.append(kw)
    return keywords


# Pre-compute keywords for each template at module load
_TEMPLATES_WITH_KEYWORDS = [
    (name, segments, _build_keywords(segments))
    for name, segments in TEMPLATES
]


def _find_anchor(text: str, anchor: str, search_start: int, search_end: int,
                 threshold: float = 0.55) -> tuple[int, int, float] | None:
    """Find best fuzzy match for anchor in text[search_start:search_end].

    Returns (match_start, match_end, score) or None.
    """
    alen = len(anchor)
    best_score = 0.0
    best_start = -1
    best_end = -1

    # Try windows of varying size around the expected anchor length
    min_window = max(1, alen - 4)
    max_window = alen + 5

    for window in range(min_window, max_window + 1):
        for i in range(search_start, min(search_end, len(text)) - window + 1):
            candidate = text[i:i + window]
            score = _similarity(candidate, anchor)
            if score > best_score:
                best_score = score
                best_start = i
                best_end = i + window

    if best_score >= threshold:
        return best_start, best_end, best_score
    return None


def _try_match(body: str, segments: list) -> tuple[dict, str, float] | None:
    """Try to match body against a template, consuming left to right.

    Returns (variables, corrected_body, avg_anchor_score) or None.
    """
    variables = {}
    corrected_parts = []
    anchor_scores = []
    pos = 0

    i = 0
    while i < len(segments):
        seg = segments[i]

        if seg[0] == "fixed":
            anchor = seg[1]

            # Search window: current pos + reasonable slack
            search_end = min(len(body), pos + len(anchor) + 12)

            result = _find_anchor(body, anchor, pos, search_end)
            if result is None:
                return None

            match_start, match_end, score = result
            anchor_scores.append(score)

            # If there's a gap between pos and match_start, that's unexpected
            # for a fixed segment at the start — but could be a preceding var
            # that was already handled. Just skip any whitespace.
            if i == 0 and match_start > pos:
                # First segment must start near the beginning
                if match_start > 3:
                    return None

            corrected_parts.append(anchor)
            pos = match_end

        elif seg[0] == "var":
            var_name = seg[1]
            var_type = seg[2]

            # Find the next fixed anchor to know where this variable ends
            next_anchor = None
            next_i = None
            for j in range(i + 1, len(segments)):
                if segments[j][0] == "fixed":
                    next_anchor = segments[j][1]
                    next_i = j
                    break

            if next_anchor is not None:
                # Find where the next anchor starts
                # Search from current pos, with enough room for variable content
                search_end = len(body)
                result = _find_anchor(body, next_anchor, pos, search_end)

                if result is None and next_i == len(segments) - 1 and len(next_anchor) <= 3:
                    # Last anchor is short (e.g. "." or "...") and missing —
                    # treat var as consuming everything, append the anchor anyway
                    var_text = body[pos:]
                    pos = len(body)
                    corrected_parts_anchor = next_anchor
                    i = next_i
                elif result is None:
                    return None
                else:
                    na_start, na_end, na_score = result
                    var_text = body[pos:na_start]

                    # Consume the next anchor too (skip it in the main loop)
                    anchor_scores.append(na_score)
                    corrected_parts_anchor = next_anchor
                    pos = na_end
                    i = next_i  # will be incremented at end of loop
            else:
                # Last segment — take everything remaining
                var_text = body[pos:]
                pos = len(body)

            # Process the variable
            var_text_stripped = var_text.strip()

            if var_type == "number":
                # Fix common OCR misreads before extracting digits
                num_text = var_text_stripped
                num_text = num_text.replace("S", "5").replace("O", "0").replace("l", "1")
                digits = re.sub(r"\D", "", num_text)
                if not digits:
                    return None
                variables[var_name] = int(digits)
                corrected_parts.append(str(int(digits)))
            elif var_type == "flag":
                is_present = _similarity(var_text_stripped, "critical") > 0.5 if var_text_stripped else False
                variables[var_name] = is_present
                if is_present:
                    corrected_parts.append("critical ")
            elif var_type == "text":
                if not var_text_stripped:
                    return None
                variables[var_name] = var_text_stripped
                corrected_parts.append(var_text_stripped)

            if next_anchor is not None:
                corrected_parts.append(corrected_parts_anchor)

        i += 1

    # Check we consumed most of the body (allow a few trailing chars)
    if pos < len(body) - 3:
        return None

    avg_score = sum(anchor_scores) / len(anchor_scores) if anchor_scores else 0.0
    corrected = "".join(corrected_parts)
    return variables, corrected, avg_score


def is_garbled(text: str) -> bool:
    """Detect lines that are too corrupted to be useful."""
    m = re.match(r"^(\d{1,2}):(\d{2})\s", text)
    if not m:
        return True
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return True
    timestamp_end = m.end()
    if ":" in text[timestamp_end:]:
        return True
    alpha = [c for c in text if c.isalpha()]
    if alpha:
        upper_ratio = sum(1 for c in alpha if c.isupper()) / len(alpha)
        if upper_ratio > 0.6 and len(alpha) > 20:
            return True
    return False


def match_line(raw_text: str) -> dict | None:
    """Try to match a log line against known templates.

    Returns a dict with type, raw, corrected, game_time, and extracted fields,
    or None if no template matches.
    """
    if is_garbled(raw_text):
        return None

    m = re.match(r"^(\d{1,2}:\d{2})\s(.+)$", raw_text)
    if not m:
        return None

    game_time = m.group(1)
    # Zero-pad single-digit hours (e.g. "8:11" -> "08:11")
    if len(game_time) == 4:
        game_time = "0" + game_time
    body = m.group(2)

    # Normalize OCR artifacts: { -> (, } -> )
    body = body.replace("{", "(").replace("}", ")")

    # Strip trailing OCR garbage (junk from adjacent UI elements)
    # Looks for a sentence-ending (. or ...) optionally followed by a bonus
    # in parens, then any trailing junk that doesn't look like real text
    garbage = re.match(
        r"^(.*\.{1,3}\s*(?:\([^)]+\))?)\s+\S.*$", body
    )
    if garbage:
        clean_part = garbage.group(1)
        leftover = body[len(clean_part):]
        # Strip if leftover is short and either: low alpha ratio, or ALL CAPS
        leftover_stripped = leftover.strip()
        alpha = sum(c.isalpha() for c in leftover_stripped)
        is_all_caps = leftover_stripped == leftover_stripped.upper() and alpha > 0
        if len(leftover_stripped) <= 30 and (alpha == 0 or alpha / len(leftover_stripped) < 0.5 or is_all_caps):
            body = clean_part

    # Extract trailing bonus suffix like (increased damage by Expose Weakness)
    bonus = None
    bonus_match = re.search(r"\s*(\([^)]+\))\s*$", body)
    if bonus_match:
        bonus = bonus_match.group(1)
        body_stripped = body[:bonus_match.start()]
    else:
        body_stripped = body

    body_lower = body.lower()

    # Try matching with bonus stripped first, then without stripping
    best_result = None
    best_score = 0.0
    matched_bonus = None

    for try_body, try_bonus in [(body_stripped, bonus), (body, None)]:
        for name, segments, keywords in _TEMPLATES_WITH_KEYWORDS:
            # Quick keyword pre-filter
            if not all(kw in body_lower for kw in keywords):
                continue
            result = _try_match(try_body, segments)
            if result is not None:
                variables, corrected_body, avg_score = result
                if avg_score > best_score:
                    best_score = avg_score
                    best_result = (name, variables, corrected_body)
                    matched_bonus = try_bonus
                    # Early exit on high-confidence match
                    if best_score > 0.85:
                        break
        if best_score > 0.85:
            break

    if best_result is not None and best_score >= 0.5:
        name, variables, corrected_body = best_result
        if matched_bonus:
            corrected_body += f" {matched_bonus}"
            variables["bonus"] = matched_bonus

        # Strip OCR-garbled article prefix from creature names
        # e.g. "A demon outcast", "& demon outcast", "4 frazzlemaw", "An energy elemental"
        if "creature" in variables:
            creature = variables["creature"]
            creature = re.sub(r"^[A&@4]\s+", "", creature)
            creature = re.sub(r"^[Aa]n?\s+", "", creature)
            variables["creature"] = creature

        return {
            "type": name,
            "raw": raw_text,
            "corrected": f"{game_time} {corrected_body}",
            "game_time": game_time,
            **variables,
        }

    return None
