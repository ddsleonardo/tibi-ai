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

### Thresholds to determine

Notebook investigation needed before committing `STAGE1_THRESHOLD` and `STAGE2_THRESHOLD`. Investigation plan: scan ~2000 frames of `prison_minus3_pt1`, plot s1/s2 score distributions, look for bimodal gap, spot-check frames at candidate thresholds. Compare resulting harvest count against existing `_crops_server_log/` output.

### Files
- New: `frame_harvesting.py`
- Unchanged: `extract_log.py`, `ocr_template.py`
- Plan: `/home/donleo/.claude/plans/whimsical-stirring-hummingbird.md`
