"""
Post-process extracted log: classify messages with templates.

Usage:
    python postprocess.py <video_path> [--output-dir output/<video>/]
"""

import argparse
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from difflib import SequenceMatcher
from multiprocessing import Pool, cpu_count
from pathlib import Path

from lib.templates import match_line

TIBIAWIKI_CREATURES_URL = "https://tibiawiki.dev/api/creatures"

# ---------------------------------------------------------------------------
# Output routing
# ---------------------------------------------------------------------------
# Maps entry type → output filename. Unrouted matched entries go to the
# default. Add new categories here as the pipeline grows (loot_log, etc.).

_OUTPUT_ROUTING: dict[str, str] = {
    "spell_cast": "spell_log.json",
    "loot":      "loot_log.json",
}
_DEFAULT_OUTPUT  = "battle_log.json"
_REJECTED_OUTPUT = "rejected_log.json"


# Hard-coded OCR fixes applied before template matching. Each entry is
# (search, replace) and is applied left-to-right with .replace(). Keep the
# list short and only add cases where the failure mode is unambiguous.
# "1 oot of " — the leading "L" in "Loot" reliably OCRs as "1".
_OCR_REPLACEMENTS: list[tuple[str, str]] = [
    ("1 oot of ", "Loot of "),
]


def _classify_entry(item: dict) -> dict:
    """Classify a single entry. Returns dict with 'matched' key."""
    text = item["text"]
    for search, replace in _OCR_REPLACEMENTS:
        text = text.replace(search, replace)
    result = match_line(text)
    base = {
        "log_source": item.get("log_source", "server_log"),
        "timestamp": item["timestamp"],
        "frame": item["frame"],
        "line": item.get("line", 0),
        "confidence": item.get("confidence", 0),
        "status": item.get("status", "new"),
    }
    if result is None:
        return {"matched": False, **base, "text": text}
    return {"matched": True, **base, **result}


def _normalize_name(name: str) -> str:
    """Strip article prefix, trailing punctuation, lowercase."""
    n = name.strip().rstrip(",.")
    n = re.sub(r"^[Aa]n?\s+", "", n)
    return n.lower()


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _fetch_creature_names() -> list[str]:
    """Fetch all creature names from TibiaWiki API."""
    print("Fetching creature database from TibiaWiki...")
    resp = urllib.request.urlopen(TIBIAWIKI_CREATURES_URL)
    names = json.loads(resp.read())
    print(f"  {len(names)} creatures loaded")
    return [n for n in names if isinstance(n, str) and n.strip()]


def _group_similar_names(names: list[str], threshold: float = 0.85) -> dict[str, str]:
    """Group OCR variants by fuzzy similarity. Returns {variant: canonical}.

    The first name in each group (i.e. the first element of `names` that
    starts a new group) becomes canonical. Callers should pass `names` sorted
    by frequency descending so the most common variant is canonical.
    """
    sorted_names = list(names)  # preserve caller's ordering

    groups = {}  # canonical -> [members]
    mapping = {}  # variant -> canonical

    for name in sorted_names:
        # Try to match against existing group canonicals
        best_match = None
        best_score = 0.0
        for canonical in groups:
            # Only compare if the name is a plausible substring or similar
            score = _similarity(name, canonical)
            if score > best_score:
                best_score = score
                best_match = canonical

        if best_match and best_score >= threshold:
            groups[best_match].append(name)
            mapping[name] = best_match
        else:
            groups[name] = [name]
            mapping[name] = name

    return mapping


def _match_to_creatures(canonical_names: set[str], creature_db: list[str]) -> dict[str, str]:
    """Match canonical entity names against the creature database.

    Returns {canonical_name: creature_name} for matches.
    """
    creature_lower = {c.lower(): c for c in creature_db}
    matches = {}

    for name in canonical_names:
        # Exact match first
        if name in creature_lower:
            matches[name] = creature_lower[name]
            continue

        # Fuzzy match
        best_score = 0.0
        best_creature = None
        for cl, original in creature_lower.items():
            score = _similarity(name, cl)
            if score > best_score:
                best_score = score
                best_creature = original

        if best_score >= 0.80:
            matches[name] = best_creature

    return matches


_CHAT_NAME_RE = re.compile(r'^\d{2}:\d{2}:\d{2} (.+?) \[\d+\]: ')


def _load_entity_map(path: Path) -> dict:
    """Load saved entity classifications from disk."""
    if path.exists():
        with open(path) as f:
            return json.load(f)
    return {}


def _seed_players_from_chat(raw_entries: list, entity_map_path: Path, non_interactive: bool = False) -> None:
    """Extract player names from local_chat entries and pre-classify them.

    Players are identified by the 'Name [level]: message' format in local chat.
    The most frequent speaker is likely the recording character — user is asked
    to confirm. Result stored in entity_map under '_you' key.

    Skips everything if entity_map already has a '_you' entry.
    """
    entity_map = _load_entity_map(entity_map_path)
    if "_you" in entity_map:
        return

    # Count raw (un-normalised) names from local_chat
    raw_counts: Counter = Counter()
    for e in raw_entries:
        if e.get("log_source") != "local_chat":
            continue
        m = _CHAT_NAME_RE.match(e.get("text", ""))
        if m:
            raw_counts[m.group(1)] += 1

    if not raw_counts:
        return

    # Normalise names and group OCR variants → canonical names with total counts
    norm_counts: Counter = Counter()
    for raw, c in raw_counts.items():
        norm_counts[_normalize_name(raw)] += c

    # Sort by frequency descending so _group_similar_names picks the most
    # common variant as canonical (it uses the first-seen name per group)
    all_norm = sorted(norm_counts.keys(), key=lambda n: -norm_counts[n])
    variant_map = _group_similar_names(all_norm)
    canonical_counts: Counter = Counter()
    for norm, canon in variant_map.items():
        canonical_counts[canon] += norm_counts[norm]

    ranked = canonical_counts.most_common()
    print("\nLocal chat players found:")
    for i, (name, count) in enumerate(ranked, 1):
        print(f"  [{i}] {name} ({count}x)")

    # Classify all as players (keys are already normalised, matching _resolve_entities lookup)
    for canon in canonical_counts:
        entity_map[canon] = "player"

    if non_interactive:
        print(json.dumps({"WEBUI_INPUT_NEEDED": "player_pick",
                          "candidates": ranked}))
        sys.exit(2)

    # Ask user to pick their character by number (default = 1, most frequent)
    while True:
        answer = input(f"\nWhich is your character? [1]: ").strip()
        if answer == "":
            choice = 1
        elif answer.isdigit() and 1 <= int(answer) <= len(ranked):
            choice = int(answer)
        else:
            print(f"    Please enter a number between 1 and {len(ranked)}")
            continue
        you_norm = ranked[choice - 1][0]
        entity_map["_you"] = you_norm
        break

    with open(entity_map_path, "w") as f:
        json.dump(entity_map, f, indent=2)
    print(f"  Your character: {entity_map['_you']}")


def _resolve_entities(clean_entries: list, entity_map_path: Path, non_interactive: bool = False) -> list:
    """Automatically classify entities as player or creature using TibiaWiki.

    Steps:
    1. Collect all entity/creature/player names from entries
    2. Normalize and group OCR variants
    3. Match against TibiaWiki creature database
    4. Unmatched entities shown to user for confirmation
    5. Apply classification to all entries
    """
    # Load cached entity map (allows skipping re-classification on re-runs)
    entity_map = _load_entity_map(entity_map_path)
    entity_map.setdefault("you", "player")  # always the recording character

    # Collect ALL name references from entries
    name_counts = Counter()
    for entry in clean_entries:
        for field in ("creature", "player", "target", "source", "entity"):
            name = entry.get(field)
            if name:
                norm = _normalize_name(name)
                if norm:
                    name_counts[norm] += 1

    all_normalized = list(name_counts.keys())
    print(f"\n{len(all_normalized)} unique entity names found")

    # Group OCR variants
    variant_map = _group_similar_names(all_normalized)
    canonical_names = set(variant_map.values())
    print(f"  Grouped into {len(canonical_names)} canonical names")

    # Filter out names already in entity_map
    unknown_canonical = {c for c in canonical_names if c not in entity_map}

    if unknown_canonical:
        # Fetch creature database
        creature_db = _fetch_creature_names()

        # Match against creatures
        creature_matches = _match_to_creatures(unknown_canonical, creature_db)

        # Auto-classify matched creatures
        for canonical, creature_name in creature_matches.items():
            entity_map[canonical] = "creature"
            # Store the corrected creature name for later use
            entity_map[f"_name:{canonical}"] = creature_name

        matched_creatures = {c for c in unknown_canonical if c in creature_matches}
        unmatched = unknown_canonical - matched_creatures

        # Filter out garbled junk (all-caps, very short, etc.)
        garbled = set()
        plausible = set()
        for name in unmatched:
            if len(name) < 3:
                garbled.add(name)
            elif name.upper() == name and len(name) > 5:
                garbled.add(name)
            else:
                plausible.add(name)

        if garbled:
            for name in garbled:
                entity_map[name] = "unknown"
            print(f"  {len(garbled)} garbled names auto-skipped")

        # Show auto-classified creatures
        if matched_creatures:
            print(f"\nAuto-classified {len(matched_creatures)} creatures:")
            for name in sorted(matched_creatures):
                creature_name = entity_map.get(f"_name:{name}", name)
                count = sum(name_counts[v] for v, c in variant_map.items() if c == name)
                print(f"  {name} -> {creature_name} ({count}x)")

        # Ask user about unmatched plausible names
        if plausible:
            if non_interactive:
                unclassified = [
                    {"name": name,
                     "count": sum(name_counts[v] for v, c in variant_map.items() if c == name)}
                    for name in sorted(plausible)
                ]
                print(json.dumps({"WEBUI_INPUT_NEEDED": "entity_classify",
                                  "unclassified": unclassified}))
                sys.exit(2)

            print(f"\n{len(plausible)} unmatched entities. These are likely players.")
            print("Confirm each as [p]layer or [c]reature.")
            print("  Enter         → player")
            print("  c             → creature (keep OCR name)")
            print("  c <real name> → creature with corrected name\n")
            for name in sorted(plausible):
                count = sum(name_counts[v] for v, c in variant_map.items() if c == name)
                while True:
                    answer = input(f"  '{name}' ({count}x) — [p]layer / [c]reature? ").strip()
                    low = answer.lower()
                    if low in ("", "p", "player"):
                        entity_map[name] = "player"
                        break
                    elif low == "c" or low == "creature":
                        entity_map[name] = "creature"
                        break
                    elif low.startswith("c "):
                        corrected = answer[2:].strip()
                        entity_map[name] = "creature"
                        entity_map[f"_name:{name}"] = corrected
                        print(f"    → creature: {corrected}")
                        break
                    else:
                        print("    Please enter 'p', 'c', or 'c <correct name>'")

    # Save entity map
    with open(entity_map_path, "w") as f:
        json.dump(entity_map, f, indent=2)
    print(f"\nEntity map saved to {entity_map_path}")

    # Build lookup: raw_name -> (type, corrected_name)
    def _resolve_name(raw_name: str) -> tuple[str, str]:
        """Returns (entity_type, corrected_name) for a raw name."""
        norm = _normalize_name(raw_name)
        canonical = variant_map.get(norm, norm)
        entity_type = entity_map.get(canonical, "unknown")
        corrected = entity_map.get(f"_name:{canonical}", canonical)
        return entity_type, corrected

    # Apply resolution to ALL entries (not just third_party)
    for entry in clean_entries:
        entry_type = entry.get("type", "")

        # Normalize creature names in standard entries
        if "creature" in entry and not entry_type.startswith("third_party"):
            _, corrected = _resolve_name(entry["creature"])
            entry["creature"] = corrected

        # Resolve third-party entries
        if not entry_type.startswith("third_party"):
            continue

        if entry_type == "third_party_damage":
            target = entry.pop("target", "")
            source = entry.pop("source", "")
            target_type, target_name = _resolve_name(target)
            source_type, source_name = _resolve_name(source)

            if target_type == "player" or source_type == "creature":
                entry["type"] = "damage_taken_by_player"
                entry["player"] = target_name
                entry["creature"] = source_name
            elif target_type == "creature" or source_type == "player":
                entry["type"] = "damage_dealt_by_player"
                entry["creature"] = target_name
                entry["player"] = source_name
            else:
                entry["target"] = target_name
                entry["source"] = source_name

        elif entry_type == "third_party_damage_no_source":
            entity = entry.pop("entity", "")
            etype, ename = _resolve_name(entity)
            if etype == "player":
                entry["type"] = "damage_taken_by_player_no_source"
                entry["player"] = ename
            elif etype == "creature":
                entry["type"] = "damage_dealt_no_source"
                entry["creature"] = ename
            else:
                entry["entity"] = ename

        elif entry_type == "third_party_mana_drain":
            target = entry.pop("target", "")
            source = entry.pop("source", "")
            target_type, target_name = _resolve_name(target)
            _, source_name = _resolve_name(source)
            if target_type == "player":
                entry["type"] = "mana_drain_by_player"
                entry["player"] = target_name
                entry["creature"] = source_name
            else:
                entry["target"] = target_name
                entry["source"] = source_name

        elif entry_type == "third_party_self_heal":
            entity = entry.pop("entity", "")
            etype, ename = _resolve_name(entity)
            if etype == "player":
                entry["type"] = "self_heal_by_player"
                entry["player"] = ename
            else:
                entry["entity"] = ename

        elif entry_type == "third_party_passive_heal":
            entity = entry.pop("entity", "")
            etype, ename = _resolve_name(entity)
            if etype == "player":
                entry["type"] = "passive_heal_by_player"
                entry["player"] = ename
            else:
                entry["entity"] = ename

        elif entry_type == "third_party_experience":
            entity = entry.pop("entity", "")
            etype, ename = _resolve_name(entity)
            if etype == "player":
                entry["type"] = "player_experience"
                entry["player"] = ename
            else:
                entry["entity"] = ename

    return clean_entries


def main():
    parser = argparse.ArgumentParser(description="Post-process log: classify messages")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default: output/<video_name>/)")
    parser.add_argument("--non-interactive", action="store_true",
                        help="Exit with code 2 + JSON sentinel instead of prompting")
    args = parser.parse_args()

    t0 = time.time()

    # Derive output directory from video filename
    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    output_dir.mkdir(parents=True, exist_ok=True)

    # Load all available log sources and tag each entry with its source
    _SOURCES = [("server_log.json", "server_log"), ("local_chat.json", "local_chat")]
    entries = []
    for filename, source_name in _SOURCES:
        p = output_dir / filename
        if p.exists():
            with open(p) as f:
                for e in json.load(f):
                    e["log_source"] = source_name
                    entries.append(e)
            print(f"Loaded {filename} ({source_name})")
        else:
            print(f"Skipping {filename} (not found)")

    # Pre-classify players found in local chat (before TibiaWiki lookup)
    entity_map_path = output_dir / "entity_map.json"
    _seed_players_from_chat(entries, entity_map_path, non_interactive=args.non_interactive)

    total = len(entries)
    print(f"Classifying {total} entries across {cpu_count()} cores...")

    # Parallel classification
    with Pool() as pool:
        results = []
        for i, result in enumerate(pool.imap(_classify_entry, entries, chunksize=100)):
            results.append(result)
            if (i + 1) % 500 == 0 or i + 1 == total:
                pct = (i + 1) / total * 100
                elapsed = time.time() - t0
                print(f"  {i + 1}/{total} ({pct:.0f}%) - {elapsed:.1f}s", end="\r")

    print()

    # Route results into output bins
    output_bins: dict[str, list] = {}
    rejected_entries: list = []

    for r in results:
        if r.pop("matched"):
            dest = _OUTPUT_ROUTING.get(r["type"], _DEFAULT_OUTPUT)
            output_bins.setdefault(dest, []).append(r)
        else:
            rejected_entries.append(r)

    # Entity resolution applies to all matched entries across all bins
    all_matched = [e for entries in output_bins.values() for e in entries]
    all_matched = _resolve_entities(all_matched, entity_map_path, non_interactive=args.non_interactive)

    # Re-bin after resolution (types may have changed during resolution)
    output_bins = {}
    for r in all_matched:
        dest = _OUTPUT_ROUTING.get(r["type"], _DEFAULT_OUTPUT)
        output_bins.setdefault(dest, []).append(r)

    # Save matched outputs
    for filename, entries in sorted(output_bins.items()):
        path = output_dir / filename
        with open(path, "w") as f:
            json.dump(entries, f, indent=2)

    # Save rejected
    rejected_path = output_dir / _REJECTED_OUTPUT
    with open(rejected_path, "w") as f:
        json.dump(rejected_entries, f, indent=2)

    # Summary
    elapsed = time.time() - t0
    n_matched = sum(len(v) for v in output_bins.values())
    print(f"\nOriginal: {total} | Matched: {n_matched} | Rejected: {len(rejected_entries)}")
    print()
    for filename, entries in sorted(output_bins.items()):
        type_counts: dict[str, int] = {}
        for e in entries:
            type_counts[e["type"]] = type_counts.get(e["type"], 0) + 1
        print(f"{filename} ({len(entries)} entries):")
        for t, c in sorted(type_counts.items(), key=lambda x: -x[1]):
            print(f"  {t}: {c}")
    print(f"{_REJECTED_OUTPUT}: {len(rejected_entries)} entries")
    print(f"\nDone in {elapsed:.1f}s")


if __name__ == "__main__":
    main()
