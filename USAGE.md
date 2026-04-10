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
python pipeline/calibrate.py videos/<video>.mp4
```

Outputs `output/<video>/calibration.json` and per-region background templates.

### 2. Harvest Frames

Scans the video sequentially, detects changed frames and saves B&W crops.

```bash
python pipeline/frame_harvesting.py videos/<video>.mp4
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
python pipeline/overlap_crops.py videos/<video>.mp4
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
python pipeline/run_ocr.py videos/<video>.mp4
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
python pipeline/postprocess.py videos/<video>.mp4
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

python pipeline/calibrate.py "$VIDEO"
python pipeline/frame_harvesting.py "$VIDEO"
python pipeline/overlap_crops.py "$VIDEO"
python pipeline/run_ocr.py "$VIDEO"
python pipeline/postprocess.py "$VIDEO"
python pipeline/analyse.py "$VIDEO"
```

## Utilities

- `python tools/learn_word_glyphs.py <video>` — auto-discover new word glyphs from a video
