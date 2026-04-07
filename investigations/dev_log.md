# Development Log

## 2026-04-07 — frame_harvesting.py design

### Prompt / Intent

Replace `extract_log.py`'s frame-scanning phase with a cleaner, more modular module called `frame_harvesting.py`. Goals:

- Use a higher binarization threshold (128 instead of 80) to eliminate pixel bleeding around yellow/green text
- Use a scale-invariant diff metric: `lit_pixels_in_absdiff / avg_lit_pixels` instead of raw mean diff
- Implement two-stage frame diffing (cheap bottom-line check first, then bottom-200px at 50% scale)
- Derive line positions from mod-13 analysis on a midpoint frame (the 13px stride = 11px glyph + 2px gap means exactly 2 phases should be zero)
- Keep overlap/scroll detection (`find_overlap`) from `extract_log.py` unchanged
- Keep OCR phase (`ocr_frames`, `assemble_entries`) from `extract_log.py` unchanged

### Key decisions

**Threshold 128 over 80**: Investigated via histogram in notebook. 128 retains only solidly-lit pixels, eliminating the "halo" of partially-lit pixels around colored text that the old threshold 80 included. This makes binarized crops cleaner and diff scores more meaningful.

**Scale-invariant diff metric**: The old `frames_differ` used `mean(absdiff(a, b))` which is diluted by empty (black) regions. The new metric `(count of lit diff pixels) / (avg lit pixels in a and b)` is proportional — 10% change always scores ~0.1 regardless of how much text is on screen.

**Two-stage diff**: Stage 1 only compares the bottom text line (cheapest signal — the most recently scrolled-in row). If that's stable, the whole frame is almost certainly stable. Stage 2 compares the bottom 200px at half resolution to confirm. This avoids redundant full-frame comparisons.

**Mod-13 line finding**: Instead of scanning for bright-pixel rows (the `detect_lines` approach in `ocr_template.py`), we average lit pixels per phase (row index mod 13) across the whole image. The 2 gap phases should average near zero across a typical frame. This is more robust to partially-empty frames.

### Threshold investigation results (prison_minus3_pt1, first 5000 frames)

- 94.6% of frames score exactly 0 on the bottom-line diff — clean separation from noise
- Distribution trough at ~0.013; noise cluster runs 0.01–0.10; real events cluster at 0.15–0.40
- Frames in the 0.10–0.40 range were inspected via sequential reads (seeking is imprecise in H.264 — always use sequential reads for verification)
- Stage 2 (bottom-200px at 50%) provided no additional discrimination: every frame passing Stage 1 also passed Stage 2 at any tested threshold
- **Final threshold: `DIFF_THRESHOLD = 0.10`** (single-stage, bottom-line only)

### Files
- New: `frame_harvesting.py`
- Unchanged: `extract_log.py`, `ocr_template.py`
- Plan: `/home/donleo/.claude/plans/whimsical-stirring-hummingbird.md`

---

## 2026-04-07 — frame_harvesting.py scoped to extraction only

### Prompt / Intent

Simplify `frame_harvesting.py` to a single responsibility: detect changed frames and save full-region crops. Remove all OCR, overlap detection, and project imports. Make the file self-contained.

### Key decisions

**No overlap/shift detection**: Removed `find_overlap` entirely. Each detected change saves the complete region crop. Downstream stages will handle scroll detection if needed.

**No project imports**: All dependencies (`remove_background`, `format_timestamp`, `load_calibration`, etc.) copied inline. Constants `GAME_LINE_STRIDE=13` and `GLYPH_HEIGHT=11` hardcoded. This makes the file a clean, standalone Stage 1 tool.

**Output renamed**: `_crops_*` → `_frames_*` to reflect that these are full crops, not trimmed overlaps.

**Manifest simplified**: `(frame_number, timestamp, crop_path)` — shift field removed.

**Calibration guard**: If no calibration file is found, exit immediately with a message pointing to `calibrate.py` rather than proceeding with a silent failure.

**Progress bar**: Live `\r`-updating bar showing %, frame count, per-region counts, and ETA. Updates every 100 frames. No extra dependencies.
