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
    ("damage_dealt", [
        ("fixed", "A "),
        ("var", "creature", "text"),
        ("fixed", " loses "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints due to your "),
        ("var", "critical", "flag"),
        ("fixed", "attack."),
    ]),
    ("damage_taken", [
        ("fixed", "You lose "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints due to an attack by a "),
        ("var", "creature", "text"),
        ("fixed", "."),
    ]),
    ("self_heal", [
        ("fixed", "You healed yourself for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    ("passive_heal", [
        ("fixed", "You were healed for "),
        ("var", "amount", "number"),
        ("fixed", " hitpoints."),
    ]),
    ("mana_gained", [
        ("fixed", "You gained "),
        ("var", "amount", "number"),
        ("fixed", " mana."),
    ]),
    ("experience_gained", [
        ("fixed", "You gained "),
        ("var", "amount", "number"),
        ("fixed", " experience points."),
    ]),
    ("player_experience", [
        ("var", "player", "text"),
        ("fixed", " gained "),
        ("var", "amount", "number"),
        ("fixed", " experience points ("),
        ("var", "reason", "text"),
        ("fixed", ")."),
    ]),
    ("item_use", [
        ("fixed", "Using one of "),
        ("var", "count", "number"),
        ("fixed", " "),
        ("var", "item", "text"),
        ("fixed", "."),
    ]),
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
                if result is None:
                    return None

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
                digits = re.sub(r"\D", "", var_text_stripped)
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
    m = re.match(r"^(\d{2}):(\d{2})\s", text)
    if not m:
        return True
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return True
    if ":" in text[5:]:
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

    m = re.match(r"^(\d{2}:\d{2})\s(.+)$", raw_text)
    if not m:
        return None

    game_time = m.group(1)
    body = m.group(2)

    best_result = None
    best_score = 0.0

    for name, segments in TEMPLATES:
        result = _try_match(body, segments)
        if result is not None:
            variables, corrected_body, avg_score = result
            if avg_score > best_score:
                best_score = avg_score
                best_result = (name, variables, corrected_body)

    if best_result is not None and best_score >= 0.5:
        name, variables, corrected_body = best_result
        return {
            "type": name,
            "raw": raw_text,
            "corrected": f"{game_time} {corrected_body}",
            "game_time": game_time,
            **variables,
        }

    return None
