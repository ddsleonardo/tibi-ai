# tibi-ai

Turn a Tibia gameplay recording into a structured combat log — every hit, crit,
charm proc, heal and loot drop as rows you can query.

No Tesseract, no model weights, no GPU. Tibia renders its Server Log in a fixed
11-pixel bitmap font, so the text can be read exactly by sliding glyph templates
across the frame with `cv2.matchTemplate`. What comes out is not a best guess —
it is the characters the game drew.

```
videos/hunt.mp4  ──▶  damage.csv        one row per hit, with crit / charm / element flags
                 ──▶  loot.csv          one row per dropped item
                 ──▶  clean_log.json    every classified log message
                 ──▶  output/tibiai.db  the same rows, queryable across every hunt
```

A browser UI on top of that runs the pipeline stage by stage, shows live logs,
and charts the result: damage spreads per spell, crit rates, charm trigger
rates, creature healing and mana drain.

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/donleo/tibi-ai.git
cd tibi-ai
uv sync --extra webui     # drop --extra webui for the pipeline alone
```

Drop your recordings in `videos/` (or point `TIBIAI_VIDEOS_DIR` elsewhere).
How you record matters — [docs/HOWTO.md](docs/HOWTO.md) covers the chat layout
and the OBS settings the OCR depends on.

## Use

Calibrate once per capture setup — this is what tells the OCR where the chat
windows are on your screen:

```bash
uv run tibiai calibrate videos/hunt.mp4
```

Then run the pipeline:

```bash
uv run tibiai run videos/hunt.mp4
```

Results land in `output/hunt/`. Every stage is also runnable on its own, which
is how you re-run just the part you changed:

```bash
uv run tibiai harvest     videos/hunt.mp4 --start 60 --end 300
uv run tibiai crops       videos/hunt.mp4
uv run tibiai ocr         videos/hunt.mp4 --workers 8
uv run tibiai postprocess videos/hunt.mp4
uv run tibiai damage      videos/hunt.mp4
uv run tibiai loot        videos/hunt.mp4
```

`uv run tibiai --help` lists everything, including the standalone tools
(`proficiency`, `learn-glyphs`, `ocr-sample`, `enrich-items`).

### Web UI

```bash
./start_webui.sh          # backend on :8000, frontend on :5173
```

Or run the halves separately — `uv run tibiai serve` and, in `frontend/`,
`bun run dev`.

## How it works

| Stage | What it does |
|-------|--------------|
| `calibrate` | Finds the Local Chat and Server Log windows in a frame, snaps the crop to the font's 13px line grid, and captures a background plate for subtraction. |
| `harvest` | Walks the video and saves one crop per frame where the log changed. Cheap pixel diffing, no OCR. |
| `crops` | Works out how many lines are genuinely new between consecutive frames and cuts one canonical crop per event, so nothing is read twice. |
| `ocr` | Reads each crop with the template matcher, in parallel across cores. |
| `postprocess` | Matches each line against message templates, resolves whether a name is a player or a creature (TibiaWiki, cached), and routes lines into battle / spell / loot logs. |
| `damage` / `loot` | Build the per-hit and per-drop tables, attribute area spells and delayed strikes to the cast that caused them, and ingest into the stats DB. |

The OCR itself is [`tibiai.core.ocr`](src/tibiai/core/ocr.py): background
subtraction, two binarization passes (white text and coloured damage numbers),
word-level glyphs matched before character-level ones, and a 3px gap rule for
word boundaries. Collision-prone pairs (`rt`, `tt`, `rf`) get their own ligature
templates.

Message classification is [`tibiai.core.templates`](src/tibiai/core/templates.py):
fixed anchors plus typed slots, matched fuzzily so a stray misread character
doesn't lose the line.

## Layout

```
src/tibiai/
    core/       OCR engine, message templates, stats DB, TibiaWiki client
    pipeline/   the ordered stages above, each runnable on its own
    tools/      diagnostics and dataset builders
    webui/      FastAPI backend
    paths.py    every path the project reads or writes
frontend/       Svelte + Vite web UI
data/           reference catalogues (items, creatures, spells, hunting places)
font_template/  glyph templates for the bitmap font
scripts/        maintenance jobs (refresh reference data, backfill the DB)
tests/          unit tests
output/         results, the stats DB and local state (git-ignored)
videos/         your footage (git-ignored)
```

Three environment variables relocate the data roots: `TIBIAI_VIDEOS_DIR`,
`TIBIAI_OUTPUT_DIR`, `TIBIAI_DATA_DIR`.

## Development

```bash
uv sync --extra webui        # includes the dev group
uv run pytest
uv run ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow and
[docs/USAGE.md](docs/USAGE.md) for the long-form guide to each stage and its flags.

## License

MIT — see [LICENSE](LICENSE).

Not affiliated with or endorsed by CipSoft GmbH. Tibia is a registered
trademark of CipSoft GmbH. This project only reads pixels from recordings you
made yourself; it does not interact with the game client.
