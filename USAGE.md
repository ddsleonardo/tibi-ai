# Tibi-AI Usage

## Prerequisites

```bash
cd ~/tibi-ai
source venv/bin/activate
```

## Pipeline

### 1. Calibrate (one-time per setup)

Select the Server Log and Local Chat region coordinates from a video frame.

```bash
python calibrate.py videos/<video>.mp4
```

Outputs `output/<video>/calibration.json` and per-region background templates.

### 2. Harvest Frames

Scans the video sequentially, detects changed frames and saves B&W crops.

```bash
python frame_harvesting.py videos/<video>.mp4
```

Options:
- `--start 60 --end 300` — process only a time range (seconds)
- `--clean` — delete previous frame output before running
- `--regions server_log local_chat` — which regions to process

Outputs:
- `output/<video>/_frames_<region>/` — B&W crop PNGs
- `output/<video>/_frames_<region>/_manifest.json`
- `output/<video>/_frames_<region>/linemap.json`

### 3. Overlap Detection

Reads the harvested frames, detects how many new lines appeared between frames,
and saves canonical crops containing only the new lines.

```bash
python overlap_crops.py videos/<video>.mp4
```

Options:
- `--clean` — delete previous crop output before running
- `--regions server_log local_chat` — which regions to process

Outputs:
- `output/<video>/_crops_<region>/` — canonical B&W crop PNGs
- `output/<video>/_crops_<region>/_manifest.json`

### 4. OCR

Reads the canonical crops and produces structured log JSON.

```bash
python run_ocr.py videos/<video>.mp4
```

Options:
- `--region server_log` — process a single region (default: both)
- `--workers 4` — number of parallel OCR processes (default: cpu_count)

Outputs:
- `output/<video>/server_log.json`
- `output/<video>/local_chat.json`

### 5. Post-process

Classifies each log line against message templates and resolves entity names
(creature vs player) using the TibiaWiki API.

```bash
python postprocess.py videos/<video>.mp4
```

Outputs:
- `output/<video>/clean_log.json` — classified entries
- `output/<video>/rejected_log.json` — unmatched lines
- `output/<video>/entity_map.json` — cached entity classifications

### 6. Analyse

Builds a damage table and detects potential message skips.

```bash
python pipeline/analyse.py videos/<video>.mp4
```

Outputs:
- `output/<video>/damage.csv`
- `output/<video>/skips.json`
- Console summary with damage stats

## Quick Start Example

```bash
cd ~/tibi-ai
source venv/bin/activate

VIDEO="videos/prison_minus3_pt1.mp4"

python calibrate.py "$VIDEO"
python frame_harvesting.py "$VIDEO"
python overlap_crops.py "$VIDEO"
python run_ocr.py "$VIDEO"
python postprocess.py "$VIDEO"
python pipeline/analyse.py "$VIDEO"
```

## Utilities

- `python learn_word_glyphs.py <video>` — auto-discover new word glyphs from a video

---

## Web UI

A browser-based alternative to the CLI that lists all videos, shows per-step
status, and lets you trigger pipeline steps with a button.

### Prerequisites (first time only)

Node.js is needed to run the frontend dev server. If you installed it via
the bundled tarball:

```bash
export PATH="$HOME/node/bin:$PATH"
```

Add that line to your `~/.bashrc` to make it permanent.

### Starting the UI

```bash
./start_webui.sh
```

This starts both the FastAPI backend (port 8000) and the Vite dev server
(port 5173), then opens `http://localhost:5173`.

Or start the two servers manually in separate terminals:

**Terminal 1 — backend:**
```bash
source .venv/bin/activate
uvicorn webui.backend.main:app --port 8000 --reload
```

**Terminal 2 — frontend:**
```bash
cd webui/frontend
bun run dev
```

### Stopping

`Ctrl-C` in the terminal where `start_webui.sh` is running kills both servers.

---

## Reference Data

### items.json — item catalogue

`items.json` contains 6,443 Tibia items. Each entry has `name`, `plural`, `article`,
and two enriched fields added by `enrich_items.py`:

- `objectclass` — item category from TibiaWiki (e.g. "Weapons", "Armor", `null` if not found)
- `proficiency` — for weapons only: list of up to 7 tiers, each containing perk objects with
  `text`, `img`, `small_img`, and `title` (icon URLs from the Fandom wiki CDN);
  `null` if the weapon has no proficiency table on the wiki

### Enriching / re-running

```bash
source .venv/bin/activate

# Both phases (idempotent — skips already-enriched items):
python enrich_items.py

# Phase 1 only — refresh objectclass for all items:
python enrich_items.py --phase objectclass --force

# Phase 2 only — refresh proficiency for all weapons:
python enrich_items.py --phase proficiency --force

# Test on a small subset without writing to disk:
python enrich_items.py --limit 10 --phase proficiency
```

**Phase 1** queries `https://tibiawiki.dev/api/items/{name}` (20 concurrent workers, ~2 min for
6,443 items). Items not found in the API receive `objectclass: null`.

**Phase 2** uses the Fandom MediaWiki parse API (`api.php?action=parse`) — the direct
`tibia.fandom.com/wiki/*` URL returns 403 due to Cloudflare, but the API endpoint returns 200.
Runs 10 workers, ~3 min for 915 weapons. Weapons without a proficiency table on the wiki
(ammunition, overcharged variants, test items) receive `proficiency: null`.
