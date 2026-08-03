# tibi-ai

A video analysis pipeline for Tibia gameplay footage. Extracts and analyses the in-game Server Log using template-matching OCR (no Tesseract).

## Project overview

**Goal:** Given a Tibia gameplay video, produce a structured damage/combat log.

**Pipeline (4 steps):**
1. `calibrate.py` — one-time: select the Server Log screen region → `calibration.json`
   - `extract_proficiency.py` — *(optional, standalone)* scan the first ~60s of a video for the Weapon Proficiency window, read the weapon + selected perks → `output/<video>/proficiency.json`. Runs directly on raw frames (own detector, no log dependency); also invoked on demand by the web UI to pre-fill the Build section.
2. `extract_log.py` — scan video for log changes, OCR each change → `output/<video>/log.json`
3. `postprocess.py` — classify log lines against message templates, resolve entity names → `clean_log.json`
4. `analyse.py` — build damage table, detect skips → `damage.csv`, `skips.json`

## Key files

| File | Role |
|------|------|
| `ocr_template.py` | Core OCR module. Template-matching using cv2.matchTemplate on an 11px bitmap font. Reusable: import `prepare_glyphs`, `ocr_crop`, `load_bg_template`. |
| `templates.py` | Message template definitions + fuzzy matcher (`match_line`). Fixed anchors + variable slots. |
| `extract_log.py` | Two-phase: sequential scan (Phase 1) → parallel OCR with ProcessPoolExecutor (Phase 2). |
| `postprocess.py` | Classifies entries, resolves player vs creature via TibiaWiki API, interactive prompt for unknowns. |
| `analyse.py` | Builds damage DataFrame (pandas), groups by attack_id (same frame = area spell), detects message skips. |
| `extract_proficiency.py` | Standalone CLI: detect the Weapon Proficiency window in a video, read weapon + perks → `proficiency.json`. |
| `lib/proficiency.py` | Core proficiency detection: window matching (`detect_window`), field reading (`read_proficiency`), layout/skeleton/OCR asset loading. |
| `calibration.json` | Screen region coordinates for the Server Log area. |
| `font_template/` | Glyph images + `glyphs.json` metadata + `bg_template.png` background for subtraction. |

## Running the pipeline

```bash
source venv/bin/activate

python extract_log.py "videos/<video>.mp4" --clean
python postprocess.py "videos/<video>.mp4"
python analyse.py "videos/<video>.mp4"
```

Useful flags for `extract_log.py`:
- `--start 60 --end 300` — process a time range (seconds)
- `--debug` — save snapshots of every changed frame to `output/<video>/debug_frames/`
- `--diff-threshold 5.0` — pixel diff sensitivity

## OCR architecture

- Font is Tibia's fixed-width bitmap font: glyphs are 11px tall, 13px stride (11 + 2 gap)
- `cv2.matchTemplate` (TM_CCOEFF_NORMED) slides each glyph across binarized line crops
- Two binarization passes: white text and colored text (green/yellow damage numbers)
- Ligatures for known collision pairs: `rt`, `tt`, `rf`
- `MIN_SPACE_GAP = 3px` determines word boundaries
- Background subtraction (`bg_template.png`) removes static UI elements before OCR

## Template matching (postprocess)

- Templates in `templates.py` define fixed anchors + variable slots (`number`, `text`, `flag`)
- Fuzzy anchor matching via `SequenceMatcher` (threshold 0.55) handles OCR errors
- Entity resolution: TibiaWiki API for creature lookup, interactive prompt for players
- Results cached in `entity_map.json` to avoid re-querying on re-runs

## Git conventions

- Commit every change — never leave completed work uncommitted in the working tree.
- Split big changes into multiple atomic commits, each a single logical unit
  (e.g. pipeline/data vs UI, or one feature per commit), rather than one large
  catch-all commit.

## Environment

- Python 3.12, venv at `./venv/`
- Key deps: `opencv-python`, `numpy`, `pandas`
- No GPU required; OCR is CPU-bound and parallelized via `ProcessPoolExecutor`

## Output structure

```
output/<video_name>/
  log.json          # raw OCR lines (from extract_log.py)
  clean_log.json    # classified entries (from postprocess.py)
  rejected_log.json # unmatched lines
  entity_map.json   # cached player/creature classifications
  damage.csv        # per-hit damage table (from analyse.py)
  skips.json        # potential missed-frame warnings
```
