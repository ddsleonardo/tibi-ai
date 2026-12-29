# tibi-ai

A video analysis pipeline for Tibia gameplay footage. Reads the in-game Server
Log and Local Chat with template-matching OCR (no Tesseract), and turns them
into a structured damage/loot log.

## Instructions

- Shortest output possible, always.

## Constraints

**Nothing that costs money, and GitHub is the only place this is hosted.**
These override any default notion of what a "production-ready" repo needs.

- **No CI/CD.** GitHub Actions was added and then deliberately removed
  (commit `17a7612`). Do not re-add it, and do not offer it as the fix for
  "nothing runs the tests automatically" — that is the accepted trade-off.
  The checks are run by hand; see Conventions.
- **Nothing hosted or deployed.** No cloud host for the web UI, no managed
  database, no container registry, no object storage, no domain. Everything
  runs on localhost.
- **No paid APIs or billable keys.** The only external endpoints are the free
  `tibiawiki.dev`, `tibia.fandom.com` and `static.tibia.com`, and their results
  are cached to disk.
- **No paid GitHub features:** Codespaces, Git LFS, private-repo Actions
  minutes.
- **No publishing elsewhere** — not PyPI, not Docker Hub. The package is built
  so it installs cleanly from a checkout, not so it can be released.

A free tier is not automatically acceptable: anything metered that can turn
into a bill is out. If a task appears to require one of these, say so and stop
rather than setting it up.

## Project overview

**Goal:** given a Tibia gameplay video, produce a structured combat log.

**Pipeline:** every stage is a subcommand of `tibiai` and a module under
`src/tibiai/pipeline/`. Each stage reads the previous one's output from
`output/<video>/`.

| # | Command | Module | Produces |
|---|---------|--------|----------|
| 1 | `tibiai calibrate` | `pipeline/calibrate.py` | `_calibration/` — regions, background plates, line map, `windows.json` |
| 2 | `tibiai harvest` | `pipeline/frame_harvesting.py` | `_frames_<region>/` — one crop per changed frame |
| 3 | `tibiai crops` | `pipeline/overlap_crops.py` | `_crops_<region>/` — canonical crops, new lines only |
| 4 | `tibiai ocr` | `pipeline/run_ocr.py` | `server_log.json`, `local_chat.json` |
| 5 | `tibiai postprocess` | `pipeline/postprocess.py` | `battle_log.json`, `spell_log.json`, `loot_log.json`, `rejected_log.json` |
| 6 | `tibiai damage` | `pipeline/damage_summary.py` | `damage.csv`, `damage_taken.csv`, `healing.csv`, `mana_drain.csv` + DB ingest |
| 6 | `tibiai loot` | `pipeline/loot_summary.py` | `loot.csv` + DB ingest |

`tibiai run <video>` chains stages 2–6, calibrating first (`--auto`) if the
video has no calibration. The web UI calibrates, harvests, crops and OCR-samples
recordings under 7 days old by itself, and reads the proficiency and
equipment of those under 10 (`webui/auto_process.py`). `tibiai proficiency` feeds no other stage: it scans the first ~60s for the Weapon Proficiency window and reads
the weapon + perks straight off raw frames.

## Layout

```
src/tibiai/
    paths.py       every path the project reads or writes — nothing else hardcodes one
    cli.py         the `tibiai` entry point; dispatch table for every stage
    core/          ocr.py, templates.py, proficiency.py, db.py, tibiawiki.py
    pipeline/      the stages above
    tools/         learn_word_glyphs.py, ocr_sample.py, enrich_items.py
    webui/         FastAPI backend (main, report, media, tasks, pipeline_state, videos_meta)
frontend/          Svelte + Vite web UI
data/              items.json, creatures.json, spells.json, hunting_places.json
font_template/     glyph PNGs + glyphs.json / words.json / spells.json + bg_template.png
scripts/           fetch_*.py (refresh data/), backfill_db.py, annotate_docs_images.py
docs/              SHOWCASE.md (tour of the UI and outputs, with screenshots),
                   HOWTO.md (game + OBS capture setup), USAGE.md (every stage's
                   flags), ASSUMPTIONS.md (what each stage takes for granted),
                   dev_log.md (design history), images/ (annotated screenshots)
tests/             pytest suite — no video and no network required
output/            results, tibiai.db, and mutable user state (git-ignored)
videos/            raw footage (git-ignored)
```

| Module | Role |
|--------|------|
| `core/ocr.py` | The OCR engine. `cv2.matchTemplate` over an 11px bitmap font. Import `prepare_glyphs`, `ocr_line`, `ocr_crop`, `load_bg_template`. |
| `core/templates.py` | Message templates + fuzzy matcher (`match_line`). Fixed anchors, typed slots. |
| `core/db.py` | SQLite store at `output/tibiai.db`. Idempotent per-video ingest; cross-hunt queries are a JOIN away. |
| `core/tibiawiki.py` | Single place the TibiaWiki API is called from (`fetch_json`). |
| `core/windows.py` | Finds the chat panes and every titled sidebar panel from their borders. |
| `core/video.py` | Sequential frame reader for scans: brightness per frame, BGR on request, GPU decoding when available. |
| `core/equipment.py` | Worn items, by comparing each inventory slot with the official item pictures; imbuements off their tracker. |
| `core/proficiency.py` | Weapon Proficiency window detection and field reading. |
| `webui/report.py` | Queries the DB and shapes JSON for the Svelte charts. |
| `webui/tasks.py` | Spawns stages as `python -m tibiai.pipeline.<stage>`, streams their logs. |

## Running it

```bash
uv sync --extra webui

uv run tibiai calibrate videos/<video>.mp4
uv run tibiai run       videos/<video>.mp4
./start_webui.sh
```

`docs/USAGE.md` has every stage's flags. Paths resolve against the package, so
commands work from any directory; `TIBIAI_OUTPUT_DIR`, `TIBIAI_VIDEOS_DIR` and
`TIBIAI_DATA_DIR` relocate the data roots.

## OCR architecture

- Tibia's font is fixed-width: glyphs are 11px tall on a 13px stride (11 + 2 gap)
- `cv2.matchTemplate` (TM_CCOEFF_NORMED) slides each glyph across binarized line crops
- Two binarization passes: white text and coloured text (green/yellow damage numbers)
- Word/phrase glyphs are matched before character glyphs — faster and they stop
  the character matcher mis-reading letters inside common words
  (`WORD_MATCH_THRESHOLD` 0.90, `MATCH_THRESHOLD` 0.85 for single characters)
- Ligatures for known collision pairs: `rt`, `tt`, `rf`, `ff`
- `MIN_SPACE_GAP = 4px` decides word boundaries — Tibia's space is 4px wide and
  a 3px gap is just inter-character spacing. `_MERGED_WORD_FIXES` patches the
  handful of phrases that genuinely sit at 3px ("yourselffor" → "yourself for")
- Only digits and `:` are matched over the timestamp zone (`TIMESTAMP_CHARS`);
  letters and symbols are matched against the message zone alone
- Background subtraction removes static UI chrome first: the per-video plate at
  `output/<video>/_calibration/bg_<region>.png`, falling back to the committed
  `font_template/bg_template.png`

## Template matching (postprocess)

- `core/templates.py` is a list of `(type_name, compiled regex, extra_fields)`,
  tried in order, first match wins. Named capture groups become result fields;
  the names in `_INT_FIELDS` are cast to int. `extra_fields` carries what the
  wording implies rather than captures — e.g. "your critical attack" sets
  `{"critical": True}`
- Two-stage matching: exact first, then again after `_normalize_body` snaps each
  token to the closest keyword in `_VOCAB` within edit distance 1, which absorbs
  one wrong character per word. Trailing bonus suffixes — `(active prey bonus)`
  — are stripped before matching and returned in `bonus`
- Entity resolution via the TibiaWiki API; OCR'd names are grouped against it
  with `SequenceMatcher` (0.85), and unknown players prompt interactively
- Cached in `output/<video>/entity_map.json` so re-runs don't re-query

## Conventions

- **Commits**: one logical unit each; split pipeline changes from UI changes.
  Never leave completed work uncommitted.
- **Paths**: always through `tibiai.paths`. Never `Path("output")` or
  `Path(__file__).parent / "data.json"`.
- **New stage**: register it in `cli.py` `_PIPELINE`, in `webui/tasks.py`
  `_STEP_MODULE`, and in `webui/pipeline_state.py` `_STEP_MARKERS`.
- **Before pushing**: `uv run ruff check .` and `uv run pytest`, plus
  `bun run check` and `bun run build` in `frontend/`. No CI runs them for you.
- **Tests**: anything that changes a number in `damage.csv` needs one.

## Environment

- Python 3.12, uv-managed venv at `./.venv/`
- Runtime deps: `opencv-python`, `av`, `numpy`, `pandas`; web UI extra adds
  `fastapi`, `uvicorn`, `pydantic`, `beautifulsoup4`
- A GPU is optional: `harvest` decodes video on an NVIDIA card if it can and
  falls back to the CPU. OCR is CPU-bound and parallelized with `ProcessPoolExecutor`.
