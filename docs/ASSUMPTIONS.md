# Pipeline assumptions

Every stage of the pipeline buys its simplicity with an assumption about how
Tibia renders and logs the game. This file collects them in pipeline order:
what each stage takes for granted, where the code encodes it, and what goes
wrong when the assumption does not hold.

The rule of thumb that everything after OCR rests on:

> **A frame is an attack.** All damage on one frame comes from one source, and
> two different sources never share a frame — with two named exceptions
> (reflection, and a rune landing on a melee swing) that the analysis layer
> keys around.

---

## Stage 1 — `calibrate.py`

**1. The two chat windows are open, undocked and in the standard layout.**
Local Chat on the left, Server Log (with loot) on the right, both fully visible
at the ⅔-mark frame `auto_detect` reads. Fewer than 3 vertical border clusters
and auto-detection raises rather than guesses; the browser UI is the fallback.

**1b. The client draws its borders the same way every time, and unscaled.**
`core/windows.py` relies on fixed pixel offsets: 7 px between the two panes'
bottom rules, the scrollbar divider 12 px inside each pane's right border, and
every sidebar panel 175 px wide with its close button in the same corner. Lines
stack upwards from the bottom rule, so `snap_to_border` gets the line grid from
the border alone. A recording rescaled by OBS breaks all of this and is not
recognised: `--auto` refuses it, and the browser flow falls back to the
heuristics in [2]–[5] and [8].

**1c. Left is Local Chat, right is Server Log.** Nothing checks this. `--auto`
would swap the two logs without noticing if the panes were swapped.

**2. The chat top border is 2 px thick; no other line across the middle of the
lower half of the screen is.**
`auto_detect` finds `y_top` by scanning the *bottom half* of the frame for the
first consecutive pair of rows ≥70% filled. Toolbar and action-bar lines are
single-pixel and would otherwise win.

**3. The chat text area ends at a full-width rule, not at the panel border.**
Every panel closes with two horizontal rules ~20 px apart (16 px at 1280p): the
separator above the chat input box, then the panel's own bottom border.
`_find_text_area_bottom` collects every row ≥ `FULL_ROW_FILL` (70%) lit across
the chat span — the densest row of *text* measured is ~40% — and stops the crop
on the upper of the last two, provided they sit within `INPUT_BOX_MAX_HEIGHT`
(60 px) of each other. One rule alone (an input box scrolled off-screen) stops
the crop there; none at all falls back to `fh - 3`, and the bottom line or two
of every crop is then whatever the player has typed into the input box.

The rule row itself is kept, one px below where the text ends. It lands in the
last line's *gap* row, never in a glyph band, so it is never read as text —
and it is the row that lets `tighten_to_lines` close on a whole stride rather
than clipping the final line's trailing gap. See [10].

**4. Window interiors are the two largest gaps between filled column clusters.**
Vertical borders are columns ≥85% lit inside the chat area. The larger of the
two gaps is the Server Log, the smaller is Local Chat, and the cluster between
them is the separator.

**5. A window's interior ends at its scrollbar, ~12 px inside its border.**
The divider between text and scrollbar is a lit column like any border, so it
closes the interior gap and the window border starts the next cluster. Each
region's right edge therefore comes from the cluster that *ends* its gap, not
the one that begins the next — otherwise the crop swallows the scrollbar, whose
moving thumb the background plate cannot subtract. A window with nothing to
scroll draws no divider and the border closes the gap instead, which is the
same edge.

**6. The chat panels never move or resize for the whole video.**
One calibration is applied to every frame of the video. Dragging a window mid-
recording invalidates everything downstream from that point. `--auto` refuses a
video whose panes differ between its three sample frames; nothing checks the rest.

**7. Both regions share the same vertical geometry.**
`post_calibration` derives `y`, `h` and `line_start_phase` from one region and
writes them to *all* of them. Only `x`/`w` differ per
region. This is what lets `harvest_video` compute one shared `LineMap`.

**8. The font's 13 px stride means exactly 2 of the 13 row phases are blank.**
11 px glyph + 2 px gap. `tighten_to_lines` averages lit pixels per `y % 13`
phase and takes the phase after the last near-zero one (< 1.0 avg lit px) as
the line start. When fewer than 2 phases are near-zero it falls back to the two
lowest — flagged in the docstring as possibly inaccurate on sparse frames.

**9. The rough crop always has at least one gap row above the first glyph.**
That is what makes `offset = rough_line_ys[0] - 1` safe and fixes
`line_start_phase = 1` for every calibrated region.

**10. A line counts as present once its 11 glyph rows fit; the trailing gap
row is optional.** `tighten_to_lines` and `find_lines` must agree on this,
or the crop and the line map disagree about how many lines the region holds.
Since lines sit on phase 1, `n` lines need `n * 13 - 1` rows. Flooring the
height to whole strides drops the last line whenever the text area ends right
after its glyphs — and that is the *newest* line, the one `frames_differ`
watches, so every update goes unnoticed until the following line pushes it into
view. The region then lags by its own inter-line interval, which for a quiet
Local Chat is ~0.5 s and is enough to break same-frame spell attribution.

**11. Somewhere in the first 30 s each region is completely empty of text.**
`scan_video_for_bg` keeps the frame with the fewest lit pixels as the background
plate. `--bg-extend` extends the search; `--bg-at` overrides it by hand. A plate
harvested from a frame that still had text leaves ghost pixels subtracted out of
every later frame.

**12. The static UI chrome never changes after the background frame.**
Background subtraction is a straight per-pixel comparison against that one
plate (`BG_DIFF_THRESHOLD = 30` per channel).

---

## Stage 2 — `frame_harvesting.py`

**13. Text is the only thing brighter than 128 after background subtraction.**
`process_frame` is bg-subtract → grayscale → threshold 128
(`BINARIZE_THRESHOLD`). Coloured damage numbers (green/yellow) are assumed
bright enough in grayscale to survive that single threshold — `binarize_colored` in
`core/ocr.py` plays no part in reading the log; the only stage that uses it is
`calibrate`, to check the background plate for leftover text.

**14. New log content always appears at the bottom; existing lines scroll up.**
`frames_differ` compares the *bottom* text line first as the cheapest signal
that something happened.

**15. If the bottom 20 lines are unchanged, nothing changed.**
`frames_differ` compares the bottom line and at most 19 above it. A change
confined to line 21 or higher, counted from the bottom, is invisible.

**16. A real new line moves ≥ 20 pixels by more than 20 brightness levels at ¼ scale.**
The cheap pre-filter (`CHEAP_PIXEL_DELTA`, `CHEAP_MIN_PIXELS`). This is an
*absolute pixel count* on purpose — the earlier mean-based filter was
scale-variant and silently swallowed the first ~50 s of Local Chat, since a mean
scales with how full the panel already is. See `dev_log.md`, 2026-08-04.
The threshold is deliberately biased toward false positives: a false positive
costs one wasted `process_frame`, a false negative loses data forever.

**17. A 10% scale-invariant pixel diff on a line means the line changed.**
`DIFF_THRESHOLD = 0.10` over `lit(absdiff) / avg(lit)`, which scores ~0.1 for a
10% change regardless of how much text is on screen.

**18. Frame number is the timeline.**
Video timestamps are `frame_number / fps` (`format_timestamp`). The reader numbers
frames from their timestamps and the average frame rate, so the recording must
have a constant one. Every later stage's `timestamp` is a position in the video,
distinct from `game_time`, which
is the in-game clock read out of the message text.

---

## Stage 3 — `overlap_crops.py`

**19. The log is append-only and only ever scrolls up.**
Never re-flows, never scrolls back, never re-wraps. `find_new_lines` looks for
the previous frame's last line somewhere *higher* in the current frame; the
distance is the number of new lines.

**20. Two renderings of the same line are ≥80% pixel-identical.**
`MIN_OVERLAP_SIMILARITY = 80.0` over the union of lit pixels. H.264 artefacts
are assumed to stay under that. The line-by-line fallback in [22] is stricter:
95% per line (`SAME_LINE`), over at least 3 lines and 60% of those comparable.

**21. A whole block does not repeat, even when a single line does.**
Step 1's single-line probe can hit on a repeated identical message; step 2's
wide-block check over the full claimed overlap is what rejects it. If a
*sequence* of lines repeats verbatim, the wide check passes too and the scroll
amount is wrong.

**22. No detectable overlap means everything on screen is new.**
A game window over part of the chat breaks the wide-block check, so
`find_shared_lines` then compares line by line, and everything below the last
shared line is new. Only if that finds nothing either,
`n_new_lines = None` → the crop is the full region and every line is emitted.
This is the failure-safe direction (duplicates rather than silence) and is why
duplicate entries are possible after a long stall or a scene cut.

**23. Canonical crops put text at rows 1, 14, 27, …**
`make_canonical_crop` pads exactly 1 gap pixel top and bottom. `run_ocr` does
not search for lines at all — it walks `y = 1, 14, 27, …` on faith
(`run_ocr.py:_ocr_canonical_crop`).

---

## Stage 4 — `run_ocr.py` + `core/ocr.py`

**24. The font is a fixed bitmap, identical across videos and installs.**
The committed glyph PNGs must match the video's pixels near-exactly for
`TM_CCOEFF_NORMED` thresholds of 0.85 (characters) and 0.90 (words) to hold.
Non-native resolution, UI scaling, aggressive re-encoding or a client font
change breaks the whole engine rather than degrading it gracefully.

**25. Only digits and `:` can appear in the first 60 px of a line.**
`TIMESTAMP_CHARS` / `LINE_END_START`. Letters, symbols and ligatures are matched
against the message zone alone, so a message body never begins before x=60.

**26. 25 consecutive empty columns after x=60 mean the line has ended.**
`find_line_end`. The window must be wide enough to step over descenders and
accents, and no real message may contain a gap that wide.

**27. A gap of ≥4 px is a word space; 3 px is inter-character spacing.**
`MIN_SPACE_GAP = 4`. The handful of phrases that genuinely render at 3 px are
patched by name in `_MERGED_WORD_FIXES` ("yourselffor" → "yourself for").

**28. Word/phrase glyphs are more trustworthy than character glyphs.**
Phrases claim their pixel range first, and character matching never even
considers a position a word glyph already occupies. Ties between phrases within
`WORD_TIE_MARGIN` (0.005) go to the *longer* phrase.

**29. A wrapped line is indented; a new message is not.**
`is_continuation_line`: fewer than 3% of the 12×11 px block at the left edge is
lit. This is a pixel test, deliberately independent of whether a glyph matched.

**30. In the Server Log, every message starts with a game timestamp.**
`assemble_entries` joins indented lines ([29]) onto the previous entry
(`join_continuations=True`). A line that is neither indented nor timestamped
becomes its own entry, which `postprocess` rejects ([32]).
**In Local Chat it does not** — every non-empty
line is its own entry.

**31. A continuation line at the top of a crop is unrecoverable and dropped.**
Accepted data loss: its parent message is in the previous crop, already emitted.

---

## Stage 5 — `postprocess.py` + `core/templates.py`

**32. A line without a parseable `HH:MM[:SS]` clock is not a message.**
`match_line` returns `None` and the entry lands in `rejected_log.json`.
`_parse_timestamp` recovers the two common OCR breakages (seconds split off by a
space, single-digit hour) but nothing beyond that.

**33. The server log's grammar is a closed set, and first match wins.**
`_TEMPLATES` is an ordered list; anything not in it is rejected rather than
partially parsed. Ordering matters where two patterns fit
the same line: `experience_gained` must precede `player_experience`, which would
otherwise read "You" as a player's name.

**34. Capitalisation is what separates a creature from a player.**
`A/An <lowercase>` is a creature; a bare capitalised name is a player. This is
the *only* disambiguator in the third-party damage templates.

**35. OCR makes at most one wrong character per fixed word.**
Stage-2 matching snaps each token to the closest `_VOCAB` word within
Levenshtein distance 1, and merges two adjacent out-of-vocab tokens to repair a
spurious space. Two errors in
one of the template's own words is a rejection. Names and numbers are not
repaired here, so a misread digit goes through unnoticed.

**36. A trailing parenthesised clause is always a bonus modifier.**
`_strip_bonus` removes it before matching and returns it in `bonus` — that is
where prey, bounty, Expose Weakness, charm names and damage reflection are read
from downstream.

**37. Names within 0.85 similarity are the same entity; ≥0.80 against TibiaWiki means it is that creature.**
`_group_similar_names` (0.85) then `_match_to_creatures` (0.80). Whatever is left
and is not obviously garbled (length < 3, or all-caps and long) is presumed to be
a player and put to the user. The answers are cached in `entity_map.json`, so a
wrong call sticks until that file is edited or deleted. The player/creature
answer no longer changes how a line is classified, since the templates decide
that ([34]); what matters downstream is the corrected creature name and `_you`.

**38. TibiaWiki's creature list is complete and matches in-game names.**
A creature the wiki lacks is put to the user as a likely player, and keeps its
OCR'd name unless they correct it.

**39. The most frequent speaker in Local Chat is the recording character.**
`_seed_players_from_chat` ranks speakers by frequency and defaults to the top
one; the user confirms. Stored as `_you`.

**40. "1 oot of" is always a misread "Loot of".**
About one loot line in five comes out this way. Hard-coded in
`_OCR_REPLACEMENTS` before template matching.

---

## Stage 6 — `damage_summary.py`

This is where the frame-as-attack rule does its work.

**41. All hits sharing a frame come from one source; two sources never share a frame.**
`build_damage_table` increments `damage_id` on every frame change and nothing
else. One area cast that struck five creatures is five rows with one id.
Two acknowledged exceptions, both handled by putting `source` into the key
downstream (`report.py:_ATTACK_KEY`):
 - **damage reflection** fires on the creature's turn and can land on the same
   frame as your own spell;
 - a rune landing on the same frame as a melee swing.

**42. A spell's cast line and its damage land on the same frame.**
`SPELL_ATTRIBUTION_FRAMES = 0` — attribution is frame *equality*, not proximity.
This is why the Local Chat harvest sensitivity matters so much: a cast line
harvested one frame late attributes nothing at all. Your own hits, logged only as
"your attack", take the casts of the character picked in `postprocess` (`_you`),
matched at 0.85 similarity. With no `_you`, they take those of every speaker who
has no hits of their own in the log, bystanders included.

**43. Rune damage follows its `Using one of N <rune>` line within 12 frames.**
`RUNE_ATTRIBUTION_FRAMES = 12`. The item_use line always *precedes* the damage
(`0 <= frame - pending_frame`), and one rune use is consumed by one damage
frame — `rune_attributed_frame` clears the pending rune once a later frame
arrives, unless a newer rune was used in between.

**44. Only `exevo`/`exori` spells deal damage.**
Everything else in `spell_log.json` is ignored for attribution, minus the
explicit `_NON_DAMAGE_SPELLS` exclusions (`exori kor`, `exori moe`).

**45. The last hit logged before `You gained N experience points` is the killing blow.**
That row gets `kill = True`, whoever dealt it and whatever was logged in between.
Kill hits are then excluded from
`amount_elem_corrected`, because a killing blow is capped at
the creature's remaining HP and understates the roll.

**46. Recovery lines directly after your damage line belong to that hit.**
`build_damage_table` walks forward from `i+1` while the type is `passive_heal`
or `mana_gained`, and assumes `battle_log.json` is still in log order. Only your
own hits get this.

**47. Hits at or under 50 damage are DoT ticks or noise.**
`MIN_DAMAGE = 50`, overridable with `--min-damage`. Reflection is explicitly
exempt (median proc ≈ 32; the cut would erase the mechanic). This is a known
bias in every rate computed downstream — a cast can lose its only surviving row
on a creature.

**48. Death Echo strikes twice off one cast: ~1 s later, at ≤ half damage.**
`_assign_echo_second_hits`. The delayed strike has no cast line of its own, so
frame-equality can never see it. Candidates are frames 0.90–1.20 s later where *every* hit is
still unattributed. They are scored by the share of hits that repeat a
first-strike hit: same creature, same crit flag, damage ≤ 50% (+2 points of
tolerance). The best one wins, and a single matching hit is enough. All hits on
that frame inherit the impact's `damage_id`, which is the
one place a `damage_id` is not strictly one frame.

**49. Damage reflection is always physical and never a cast.**
`REFLECT_ELEMENT = "physical"`, never gets rune or spell attribution.

**50. Unattributed damage from other players is invisible, not missing.**
Other players' runes and melee are not logged, so their leftover unsourced hits
are filled with `"(unknown)"` rather than dropped — after spell attribution, so
it cannot mask their real casts.

**51. A player other than you with fewer than 500 hits is not a participant.**
`_normalise_players(min_hits=500)` maps them to `None` and they are dropped.
`--min-hits` lowers it for short clips. Name variants within 0.75 similarity are
merged into the most frequent spelling.

**52. Resistance is a plain multiplier on damage.**
`amount_elem_corrected = amount / resistance`. Crit, prey, bounty and Expose
Weakness are left in. Anything with an unknown element (weapon attacks
included) or resistance stays NaN rather than being guessed, as do kills ([45])
and every hit tagged with a charm.

**53. TibiaWiki resistances match the game version in the footage.**

**54. Mana Buffer is not a mana drain.**
It rides the same log line but is an order of magnitude larger (thousands vs a
median ~90), so `_MANA_BUFFER` rows are excluded from `mana_drain.csv`.

**55. Summons are excluded entirely.**
Classified once per video by the user, cached in `summons.json`, and applied to the
damage, healing, mana-drain and damage-taken tables alike.

**55b. A victim named with an article is a creature, not a player.**
`build_damage_taken_table` drops "A gorger inferniarch loses …" and keeps every
other name as a player's.

---

## Stage 6 — `loot_summary.py`

**56. One `Loot of …` line is exactly one kill.**
`loot_id` is the enumeration index of the entry, so kills per creature = distinct
`loot_id` count. Empty drops are kept as an `item="nothing", count=0` row
precisely so that count stays correct.

**57. The item list is comma-separated, and quantity is a leading integer.**
`a`/`an` → 1, `N items` → N. Plurals resolve through `data/items.json`, with a
naive trailing-`s` retry for items TibiaWiki has no `plural` for. Unknown items
are still recorded under their cleaned raw text so they surface in `loot.csv`.

---

## `extract_proficiency.py` (automatic in the web UI)

**58. The Weapon Proficiency window is opened in the first ~60 s, and the last opening is canonical.**
Players often open it once on the wrong weapon before correcting.

**59. The window is draggable but internally fixed.**
`detect_window` template-matches the title-bar skeleton anywhere in the frame,
and every field box from `layout.json` is translated by the offset. Field
geometry relative to the title bar never changes.

**60. Proficiency text has no timestamp zone and may be centred.**
Hence `_ocr_band`'s generic 2D glyph matching instead of `ocr_line`, which bakes
in the Server Log's left-aligned layout.
Perks can be swapped in the game for ones the weapon doesn't list, so a reading
counts as a listed perk only if its words and numbers match one in that column.
Otherwise the web UI keeps it as read and marks it swapped.

## `extract_equipment.py` (automatic in the web UI)

**The equipment halfway through the video stands for the whole hunt.** Swaps
before or after are not seen.

**The interface is drawn at 1:1.** Items are compared pixel for pixel, so a
rescaled recording is reported as having no inventory.

**An item is only named when nothing else looks as close.** Otherwise its picture
is shown. Two states of one item (charged and not) count as one, told apart by
the timer.

---

## Downstream: `core/db.py` and `webui/report.py`

Not pipeline stages, but they inherit and extend the same rules.

**61. Ingest is idempotent per video stem.**
`_ingest` deletes the video's rows and re-inserts. Re-running a stage never
double-counts.

**62. One attack = `(player, damage_id, source)`.**
`_ATTACK_KEY`. Player is in the key because two players can hit on the same
frame; source is in the key because of the exceptions in [41].

**63. A critical is rolled once per attack, not once per creature hit.**
Crit rates count over attacks, never over damage instances — otherwise one area
spell's single roll counts as many, weighting the rate by how crowded the screen
happened to be.

**64. Charms come in two kinds the log tags identically, so the split is hard-coded.**
`CRIT_CHARMS` (low blow, savage blow) *modify* the hit they are tagged on — the
row is ordinary damage that was amplified. Every other tagged charm is a proc:
the row **is** the extra damage instance, emitted just before the real hit.
Savage Blow has no roll of its own, so its measured "trigger rate" is really the
character's crit rate.

**65. A player below 1 damage instance per minute of footage is noise.**
`MIN_INSTANCES_PER_MINUTE`, which gates whether they get their own analysis tab.

**66. Hits on consecutive log messages are one moment.**
`_moments` joins hits by the same kind of creature on the same player when they
directly follow each other in the server log (`log_pos` in `damage_taken.csv`).
Any other message in between, a new video frame or a new game second splits them.

**67. A charm's worth in a planned hunt is priced from the character's recordings.**
`webui/charm_planner.py`. Attacks, damage and damage taken per kill are averaged over
the three latest recordings of each creature, then scaled to 1,000 kills of the
planned mix. A creature never recorded gets the character's usual attacks and damage
per HP; what it deals is left unknown. Kills are the whole party's, so the figures
carry the party size of those recordings. Effects are TibiaWiki's formulas; crit
chance and crit bonus are measured, with Low Blow and Savage Blow taken out. A
creature holds one major and one minor charm. Damage charms are placed first and
Dodge takes what is left. Parry reads low (it reflects damage before the player's
protections), Carnage is counted as hitting one neighbour per trigger, and leech
ignores any area-spell reduction. The planner does not know which bestiary entries
are complete.
