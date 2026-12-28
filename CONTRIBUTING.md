# Contributing

## Setup

```bash
uv sync --extra webui     # installs the package, the web UI extra and the dev group
```

That installs `tibi-ai` in editable mode, so `tibiai` on the command line and
`from tibiai import ...` both point at your working tree.

The frontend needs [bun](https://bun.sh/):

```bash
cd frontend && bun install
```

`./start_webui.sh` runs both halves and restarts the backend when a file under
`src/tibiai/` changes. A restart cancels an automatic stage that is running and
loses track of one you started, so let stages finish before you save.

While it is up, the backend calibrates, harvests, crops and OCR-samples recordings
under 7 days old in `videos/` by itself. Expect those stages to start without you.

## Before you push

```bash
uv run ruff check .       # add --fix to apply what it can
uv run pytest
cd frontend && bun run check && bun run build
```

There is no CI — these are the checks, and running them is on you.

## Where things live

| Path | What belongs there |
|------|--------------------|
| `src/tibiai/core/` | Reusable engines with no CLI of their own: OCR, message templates, the stats DB, the TibiaWiki client. |
| `src/tibiai/pipeline/` | One module per pipeline stage. Each keeps a `main()` and stays runnable as `python -m tibiai.pipeline.<stage>`. |
| `src/tibiai/tools/` | Diagnostics and dataset builders — useful, but not part of a normal run. |
| `src/tibiai/webui/` | FastAPI backend. Route handlers stay thin; analysis logic goes in `report.py` or the pipeline. `auto_process.py` decides which stages start by themselves. |
| `frontend/` | Svelte web UI: pages in `src/routes/`, components and API helpers in `src/lib/`. |
| `src/tibiai/paths.py` | Every filesystem location. Nothing else should hardcode a path. |
| `data/` | Reference catalogues, committed. Refreshed by `scripts/fetch_*.py`, `tibiai fetch-spells` (spells) and `tibiai enrich-items` (weapon data). |
| `scripts/` | Maintenance jobs run by hand. |
| `font_template/` | Glyph templates. Accepting new words on the web UI's Pipeline tab, or `tibiai learn-glyphs`, adds to `words/` and `words.json`. |
| `tests/` | Tests that need no video and no network. |

## Adding a pipeline stage

1. Write the module under `src/tibiai/pipeline/` with a `main()` that parses
   `sys.argv` and a `--output-dir` override.
2. Resolve every path through `tibiai.paths` — never relative to the working
   directory.
3. Register it in `_PIPELINE` in [`cli.py`](src/tibiai/cli.py), and in
   `_RUN_STAGES` if `tibiai run` should chain it, along with whatever flag keeps
   it non-interactive.
4. If the web UI should run it, add it to:
   - `_STEP_MODULE` in [`tasks.py`](src/tibiai/webui/tasks.py), and
     `_STEP_EXTRA_ARGS` if it needs a flag to keep it from prompting
   - `_STEP_MARKERS` and `STEP_ORDER` in
     [`pipeline_state.py`](src/tibiai/webui/pipeline_state.py)
   - `STEP_INFO` in [`steps.ts`](frontend/src/lib/steps.ts), for its name and
     description
5. If it should start by itself, add it to `STEPS` in
   [`auto_process.py`](src/tibiai/webui/auto_process.py) to run on every recent
   recording, or to `_FOLLOW_UP` in `tasks.py` to run after another stage. A stage
   in `STEPS` has to finish without asking the user anything.

## Conventions

- **Commits**: one logical change each — pipeline and UI changes go in separate
  commits. Start the subject with the area it touches (`webui:`, `damage:`, `ocr:`,
  `docs:`).
- **Comments**: explain why a rule exists, not what the line does. The game
  mechanics behind a threshold are the valuable part.
- **Tests**: anything that changes a number in `damage.csv` needs one.
- **Line length**: 100 characters, though the aligned constant tables run wider
  on purpose and `E501` is off.
