# Tibi-AI Usage

## Prerequisites

```bash
cd ~/tibi-ai
source venv/bin/activate
```

## Pipeline

### 1. Calibrate (one-time)

Select the Server Log region coordinates from a video frame.

```bash
python calibrate.py videos/<video>.mp4
```

Outputs `calibration.json` with the region coordinates.

### 2. Extract Log

Scans video for changes in the Server Log region, OCRs each change using
template-matching, and outputs raw log lines.

```bash
python extract_log.py videos/<video>.mp4
```

Options:
- `--start 60 --end 300` — process only a time range (seconds)
- `--clean` — delete previous output before running
- `--debug` — save snapshots of every changed frame
- `--diff-threshold 5.0` — pixel diff threshold for change detection
- `--output-dir output/custom/` — custom output directory

Outputs `output/<video_name>/log.json`.

### 3. Post-process

Classifies each log line against message templates and resolves entity names
(creature vs player) using the TibiaWiki API.

```bash
python postprocess.py videos/<video>.mp4
```

Outputs:
- `output/<video_name>/clean_log.json` — classified entries
- `output/<video_name>/rejected_log.json` — unmatched lines
- `output/<video_name>/entity_map.json` — cached entity classifications

### 4. Analyse

Builds a damage table and detects potential message skips.

```bash
python analyse.py videos/<video>.mp4
```

Outputs:
- `output/<video_name>/damage.csv`
- `output/<video_name>/skips.json`
- Console summary with damage stats

## Quick Start Example

```bash
cd ~/tibi-ai
source venv/bin/activate

# Run full pipeline on a video:
python extract_log.py "videos/2026-03-01 17-00-50.mp4" --clean
python postprocess.py "videos/2026-03-01 17-00-50.mp4"
python analyse.py "videos/2026-03-01 17-00-50.mp4"
```

## Utilities

- `python ocr_template.py <image>` — OCR a single frame image (for testing)
- `python view_log.py <output_dir>` — View log grouped by frame
- `python scan_frames.py <video>` — Phase 1 only (save crops without OCR)
- `python ocr_frames.py <output_dir>` — Phase 2 only (OCR saved crops)
