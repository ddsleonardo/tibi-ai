# Usage

Every stage is a subcommand of `tibiai`. The examples use `uv run tibiai …`;
inside an activated venv, plain `tibiai …` works the same, as does
`python -m tibiai.pipeline.<stage>` if you prefer addressing modules directly.

Paths resolve against the package, not your shell — you can run these from
anywhere.

## The short version

```bash
uv run tibiai run videos/hunt.mp4   # calibrates first if needed, then everything else
```

`tibiai run --from ocr videos/hunt.mp4` resumes partway through, which is what
you want after changing something mid-pipeline.

In a terminal, `run` stops to ask which character is yours, whether an unknown
name is a player or a creature, and which creatures are summons. Answers are
saved in `output/<video>/`, so a re-run does not ask again. Without a terminal
it exits with code 2 and prints the command to resume with.

---

## 1. Calibrate

Finds the Local Chat and Server Log windows from their borders, tightens the
crop onto the font's 13px line grid and captures a background plate for
subtraction. It also records every titled window in the sidebars (Skills, Hunt
Analyser, each open backpack ...).

This normally happens by itself: `tibiai run` calibrates a video that has no
calibration, and so does the web UI for recordings under 7 days old
(see [Web UI](#web-ui)). Run it by hand to check or adjust the regions in the browser.

```bash
uv run tibiai calibrate videos/hunt.mp4
uv run tibiai calibrate videos/hunt.mp4 --auto          # browser only if detection is unsure
uv run tibiai calibrate --new                           # --auto, for every uncalibrated video
uv run tibiai calibrate videos/hunt.mp4 --rescan-bg     # redo the background only
uv run tibiai calibrate videos/hunt.mp4 --no-browser    # serve the page without opening it
```

Writes `output/hunt/_calibration/` — `calibration.json`, `bg_<region>.png`,
`linemap_<region>.png`, and `windows.json` with its overlay `windows.png`.
Titles in `windows.json` are as drawn, so long ones end in `...`.

`--auto` needs the same chat borders in at least two of three frames across the
video. With `--no-browser` it fails instead of asking, which is what the web UI
uses. Check for a warning about text left in a background plate: it means the
chat was not cleared in the first 30 seconds (see [HOWTO.md](HOWTO.md)).

If you run `tibiai harvest` directly on a video without a calibration, it falls
back to `output/calibration.json`.

## 2. Harvest frames

Automatic in the web UI for recordings under 7 days old, and part of `tibiai run`.
Run it by hand to change a flag or redo it.

Walks the video and saves one crop per frame where a chat region changed. Pixel
diffing only — no OCR, so this is the cheap pass over the whole recording.

```bash
uv run tibiai harvest videos/hunt.mp4
uv run tibiai harvest videos/hunt.mp4 --start 60 --end 300    # a time range, seconds
uv run tibiai harvest videos/hunt.mp4 --clean                 # discard previous output
uv run tibiai harvest videos/hunt.mp4 --region server_log     # one region only
uv run tibiai harvest videos/hunt.mp4 --diff-threshold 5.0    # diff sensitivity
uv run tibiai harvest videos/hunt.mp4 --no-gpu                # decode on the processor
```

Decodes on an NVIDIA card when there is one that can, otherwise on the
processor. The crops are the same either way. `--workers` sets the number of
processes.

Writes `output/hunt/_frames_<region>/` with `_manifest.json` and `linemap.json`.

## 3. Canonical crops

Automatic in the web UI for recordings under 7 days old, and part of `tibiai run`.
Run it by hand to change a flag or redo it.

Works out how many lines are genuinely new between consecutive frames, and cuts
one crop per event containing only those lines. This is what stops a message
being read — and counted — twice.

```bash
uv run tibiai crops videos/hunt.mp4
uv run tibiai crops videos/hunt.mp4 --clean
```

Writes `output/hunt/_crops_<region>/` with `_manifest.json`. In a canonical
crop, text rows always sit at pixel rows 1, 14, 27, … so the OCR stage never
has to search for them.

A frame that shares no lines with the one before is a full skip, and every line
in it is kept. The web UI counts them on the **Crop new lines** card and shows
both sides of each, along with the frames where a game window covered part of the
chat and only the lines still visible could be matched. **Browse video** steps
through the recording around one: ← → by frame (Shift for 10), ↑ ↓ by skip.

## 4. OCR

Reads each crop with the template matcher, in parallel across cores.

```bash
uv run tibiai ocr videos/hunt.mp4
uv run tibiai ocr videos/hunt.mp4 --workers 8
uv run tibiai ocr videos/hunt.mp4 --region server_log
```

Writes `output/hunt/server_log.json` and `local_chat.json`.

## 5. Post-process

Matches each line against the message templates, resolves whether a name is a
player or a creature (TibiaWiki, cached in `entity_map.json`), and routes the
result into the battle, spell and loot logs.

```bash
uv run tibiai postprocess videos/hunt.mp4
uv run tibiai postprocess videos/hunt.mp4 --non-interactive   # never prompt
```

Writes `battle_log.json`, `spell_log.json`, `loot_log.json`,
`rejected_log.json` and `entity_map.json`.

`rejected_log.json` is the file to read when numbers look wrong — it holds
every line no template claimed.

## 6. Damage and loot tables

```bash
uv run tibiai damage videos/hunt.mp4
uv run tibiai loot   videos/hunt.mp4

uv run tibiai damage videos/hunt.mp4 --min-damage 0    # keep DoT ticks too
uv run tibiai damage videos/hunt.mp4 --min-hits 100    # who counts as a player
```

`damage` writes `damage.csv`, `damage_taken.csv`, `healing.csv` and `mana_drain.csv`; `loot` writes
`loot.csv`. Both also ingest into `output/tibiai.db`, replacing that hunt's
existing rows, so re-running never doubles anything.

The damage stage asks once which creatures are summons and stores the answer in
`summons.json`. With `--non-interactive` it stops instead of asking.

---

## Tools

```bash
uv run tibiai proficiency  videos/hunt.mp4    # read the Weapon Proficiency window
uv run tibiai equipment    videos/hunt.mp4    # read worn items and imbuements
uv run tibiai ocr-sample   videos/hunt.mp4    # sanity-check a few frames, find new words
uv run tibiai learn-glyphs videos/hunt.mp4    # review new words in the terminal
uv run tibiai enrich-items                    # add wiki data to data/items.json
uv run tibiai fetch-spells                    # refresh data/spells.json
```

**`ocr-sample`** is the fastest way to tell whether a calibration is good
before committing to a full run. It also does the `learn-glyphs` scan and keeps
the words it finds for review in the web UI, where **Results** shows each line
above the text read from it, coloured by the kind of glyph that matched. Select
part of a line there to disable its word glyph for that video, or to save it as
a new word glyph for every video.

Every line is also read with character glyphs alone. Word glyphs that disagree
with that reading are flagged at the top: one can win on a word it merely
resembles, like "tree" on "true".

`--random` (**5 random frames** in the web UI) reads other frames and skips the
scan.

**`learn-glyphs`** samples frames, finds runs of characters that matched
near-perfectly, and offers them as whole-phrase templates. Confirmed ones land
in `font_template/words/` and are registered in `words.json`; matching a phrase
in one shot is both faster and more reliable than assembling it letter by letter.

**`equipment`** is automatic too. It looks halfway through the video; `--at 600`
picks another second. Imbuements need the Imbuements tracker open. The first run
downloads ~1,800 item pictures from `static.tibia.com` into
`output/_item_sprites/`. To teach it an imbuement, save its 32x32 cell as
`font_template/imbuements/<name>.png`.

**`proficiency`** is automatic in the web UI for recordings under 10 days old. It
can also rebuild its own detection assets from a frame where
the window is open:

```bash
uv run tibiai proficiency videos/hunt.mp4 --extract-skeleton --at 9
```

Reference data under `data/` is committed, so `enrich-items` and `fetch-spells`
are only needed after a game update. `scripts/fetch_items.py`,
`fetch_creatures.py` and `fetch_hunting_places.py` refresh the rest.
Run `fetch_items.py` before `enrich-items`, which then only has the proficiencies
of new weapons left to fetch.

---

## Web UI

```bash
./start_webui.sh          # backend on :8000, frontend on :5173
```

It lists every video with per-step status, runs any stage with live logs, and
charts the results — damage spread per spell, crit rates, charm trigger rates,
creature healing and mana drain.

While it is up, the backend calibrates, harvests, crops and OCR-samples
recordings under 7 days old by itself, one at a time and newest first, then
reads the Weapon Proficiency window and the worn equipment (up to 10 days old). New words
wait on the Pipeline tab for your review. The age comes from the date in the
filename, or the file's modification time without one. Progress shows live in
the bar at the bottom of every page. Older videos wait for you to run them.

**Parse messages** starts by itself once **Read text** finishes. Re-run it alone
after a template change, or to answer the player-or-creature questions again.

To run the halves separately:

```bash
uv run tibiai serve --reload      # backend
cd frontend && bun install && bun run dev        # frontend
```

---

## Output layout

```
output/
  tibiai.db               every hunt's rows, queryable across hunts
  videos.json             per-video metadata (dungeon, party, level, tags)
  hunt_presets.json       Hunt Planner presets
  calibration.json        optional fallback calibration
  <video>/
    _calibration/         calibration.json, background plates, line maps, windows.json
    _frames_<region>/     harvested crops + manifest
    _crops_<region>/      canonical per-event crops + manifest
    server_log.json       OCR output
    local_chat.json
    battle_log.json       classified entries, by category
    spell_log.json
    loot_log.json
    rejected_log.json     lines no template matched
    entity_map.json       cached player/creature classifications
    damage.csv            one row per hit
    damage_taken.csv      one row per hit on a player, with its place in the server log
    healing.csv           creature self-heals
    mana_drain.csv        mana taken off players
    loot.csv              one row per dropped item
    proficiency.json      weapon + perks, if the window was on screen
    equipment.json        worn items + imbuements, halfway through
```

[SHOWCASE.md](SHOWCASE.md#the-files-you-get) explains the columns of `damage.csv`.

Set `TIBIAI_OUTPUT_DIR`, `TIBIAI_VIDEOS_DIR` or `TIBIAI_DATA_DIR` to move any
of these roots elsewhere.

---

## Reference data

`data/items.json` holds 6,443 items with `name`, `plural`, `article`, and two
fields added by `tibiai enrich-items`:

- `objectclass` — category from TibiaWiki (`"Weapons"`, `"Armor"`, … or `null`)
- `proficiency` — for weapons, up to 7 perk tiers with text and icon URLs, or
  `null` where the wiki has no proficiency table

```bash
uv run tibiai enrich-items                              # both phases, skips done items
uv run tibiai enrich-items --phase objectclass --force  # refresh categories
uv run tibiai enrich-items --phase proficiency --force  # refresh weapon perks
uv run tibiai enrich-items --limit 10                   # try it on a subset
```

The proficiency phase needs the `webui` extra (`uv sync --extra webui`).

Phase 1 queries `tibiawiki.dev` (20 workers, ~2 min). Phase 2 goes through the
Fandom MediaWiki parse API — the plain `tibia.fandom.com/wiki/*` URLs return 403
behind Cloudflare, but `api.php?action=parse` answers normally (10 workers,
~3 min for 915 weapons).
