# Development Log

## 2026-04-17 — Critical hit & charm rate charts in battle_analysis.py

### Prompt / Intent

Add three new bar-chart sections to `battle_analysis.py` analysing critical hit rates and charm trigger rates:

1. **Critical hit rate per creature** — of all cast-target pairs, how often was each creature critically hit?
2. **True critical hit rate per spell** — of all casts, how often did a spell produce a true crit (every target hit critically)?
3. **Charm trigger rates** — per charm per creature, how often does the charm trigger?

### Key decisions

**Two charm categories**: Charms split into per-cast modifiers (`low blow charm`, `savage blow charm`, stored in `_PER_CAST_CHARMS`) and per-hit proc charms (zap, freeze, etc.). The former appear as bonus modifiers on the base hit row; the latter generate separate hit rows with `source=None`.

**Crit rate per monster includes low-blow crits**: The filter for chart 4 keeps rows where `charms` is either None or in `_PER_CAST_CHARMS`. This means low-blow-modified crits contribute to the creature's crit rate (as they should — the creature was critically hit). Separate proc rows (zap/freeze) are excluded.

**True crits exclude low-blow**: Chart 5 uses `charms.isna()` filter, so low-blow-crit rows are dropped before checking whether all hits in a damage_id were critical. A cast where only the low-blow-targeted creature critted will not appear as a true crit.

**Kill-hit handling for proc charms**: For proc charms (chart 6), the denominator (`non_charm_hits`) excludes kill hits — a killed creature could never have generated a charm proc on that hit. The numerator (`charm_hits`) includes kill hits since those procs did happen.

**Dedup for per-cast charms**: Low blow and savage blow rates are computed after `groupby(["damage_id", "creature"]).apply(any)` — one data point per cast-target pair. Proc charm rates use no dedup.

**`_bar_fig` helper**: New helper parallel to `_box_fig`. Supports multiple traces (grouped bars), dark theme, percentage y-axis.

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

## 2026-04-08 — Line finding moved to calibration

### Prompt / Intent

`frame_harvesting.py` was re-deriving line positions (mod-13 phase analysis) on every run by seeking to the midpoint frame. Since line positions are a fixed property of the screen region layout, this belongs in calibration — computed once and stored.

### Key decisions

**Phase computed once per calibration**: `calibrate.py` now calls `_compute_line_start_phase()` after `snap_to_grid` and stores `line_start_phase` in each region entry of `calibration.json`. Both regions share the same phase (they're vertically aligned), so it's computed from `local_chat` and applied to both.

**No midpoint frame read in frame_harvesting**: `harvest_video()` builds `LineMap` objects directly from `calibration["line_start_phase"]` — no video open, no seeking. `find_lines()` signature changed: `region` is the first arg; `frame`/`bg_bgr` are optional and only used if `line_start_phase` is absent (legacy calibration files).

**One shared line map**: All regions share the same `line_ys` (identical `y` and `h`). Line positions are computed once; per-region `LineMap` objects differ only in `crop_width`.

**Legacy fallback**: If calibration lacks `line_start_phase`, `find_lines` falls back to the old mod-13 derivation from a supplied frame (with a warning to re-run `calibrate.py`).

### Files

- Modified: `calibrate.py`, `frame_harvesting.py`

---

## 2026-04-08 — overlap_crops.py: Stage 2 overlap detection and canonical cropping

### Prompt / Intent

New file `overlap_crops.py` (Stage 2). Reads `_frames_*/` B&W crops from Stage 1, detects how many new log lines appeared between consecutive frames, and saves canonical crops to `_crops_*/`.

### Key decisions

**Two-stage probe algorithm**: Rather than the old brute-force scan over all pixel-shift multiples (`extract_log.find_overlap`), the new approach is:
1. Single-line probe: compare last line of prev against each line of curr (except the last, which must be new), scanning from the bottom up. The last line of prev should appear one stride higher per new line scrolled in.
2. Wide block check on a probe hit: compare the full claimed overlap region (last k+1 lines of prev vs first k+1 lines of curr). Confirms the result and handles false positives from repeated identical messages.

**Same thresholds**: `MIN_OVERLAP_SIMILARITY = 80.0` and `OVERLAP_WITHIN_PCT = 2.0` copied verbatim from `extract_log.find_overlap`.

**Canonical crop format**: Each saved PNG contains only the new lines, padded with exactly 1 gap pixel on top and 1 on bottom. Text lines are therefore always at pixel rows `1, 14, 27, ...` (= `1 + n × 13`) — the crop is self-describing for downstream OCR. Height is exactly `n_new × GAME_LINE_STRIDE` pixels.

**LineMap persistence**: `frame_harvesting.harvest_video()` now writes `_frames_<region>/linemap.json` after detecting line positions. Stage 2 loads this instead of needing the video file — `--clean` on Stage 2 cannot accidentally re-trigger Stage 1.

**Manifest format**: 4-tuple `(frame_number, n_new_lines, timestamp, crop_path)` where `n_new_lines` is `null` (JSON) for full-scroll frames (first frame or no detectable overlap).

**`--clean` safety**: only removes `_crops_*` folders, never `_frames_*`.

### Output

- `_crops_server_log/` and `_crops_local_chat/` with canonical B&W PNGs + `manifest.json`
- First 60 seconds of `prison_minus3_pt1`: server_log 3 full / 34 partial, local_chat 2 full / 1 partial

### Files

- New: `overlap_crops.py`
- Modified: `frame_harvesting.py` (LineMap.to_dict/from_dict, linemap.json write)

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

---

## 2026-04-09 — New OCR module (`ocr.py`) + word glyph auto-discovery

### Prompt / Intent

Rewrite the OCR line-extraction logic in a new file `ocr.py`, replacing `ocr_template.py` (which is kept but will eventually be deleted once `ocr.py` is validated). Also add `learn_word_glyphs.py` to auto-discover new word glyphs from video frames.

Goals:
- Line-end trimming: stop matching templates over empty right-hand space
- Continuation line detection: flag indented wrapped messages at the pixel level
- Word-glyph padding in JSON: store `left_pad`/`right_pad` per phrase rather than hardcoding in Python
- Better overlap resolution: pick best-per-x-start word glyph (longest phrase wins ties), then greedy-by-score for characters
- Thorough inline comments explaining the reasoning behind each design choice

### Key decisions

**New file, not a rewrite of `ocr_template.py`**: `ocr_template.py` continues to work as-is so the existing `extract_log.py` pipeline is not broken during development. `ocr.py` will replace it once validated.

**Line-end trimming (`find_line_end`)**: slides a 25-column window starting at x=60 (past the timestamp). The first position where all 25 columns are empty marks the end of the message content. Clipping the line here (plus 3 trailing columns for template context) prevents the right-hand empty space from generating spurious low-score hits.

**Continuation detection (`is_continuation_line`)**: checks whether fewer than 3% of the 132 pixels (12 cols × 11 rows) at the left edge of the line strip are lit. In Tibia, continuation lines are indented and have no timestamp — this check is more reliable than inspecting the x-position of the first matched glyph.

**Padding stored in `words.json`**: each phrase entry now has `left_pad` and `right_pad` integer fields. These are applied at match time in `ocr_line`. Default is 3/3; uppercase-starting phrases use left=1 (they sit close to the preceding word); certain end-anchored phrases use right=1. The image files remain unpadded — padding is a matching artefact, not part of the glyph.

**Ligatures loaded from disk**: `lig_rt.png`, `lig_tt.png`, `lig_rf.png`, `lig_ff.png` are now actual files in `font_template/glyphs/` and registered in `glyphs.json`. `prepare_glyphs()` no longer builds them in code — it simply applies symmetric (1,1) padding to any multi-character key.

**Word glyph overlap resolution**: collect all hits above threshold, group by text-start x-value, pick highest score (break ties within 0.5% by longest phrase), then sweep left-to-right with `occupied_until`. This replaces the old `has_false_space` guard.

**Character glyph matching**: collect ALL hits from ALL glyphs into one list, sort by score descending, pick greedily. A token is rejected if it overlaps any already-accepted token (word or character). This ensures highest-confidence matches always win regardless of processing order.

**`_ocr_line_raw_tokens`**: private helper that runs character-only OCR and returns per-token scores. Used by `learn_word_glyphs.py` to detect perfect runs without coupling the discovery script to internal OCR logic.

**`learn_word_glyphs.py`**: samples ~0.1% of video frames (configurable), OCRs each line character-by-character, finds runs of ≥ 3 consecutive characters all scoring ≥ 0.9999, deduplicates across frames, and presents each candidate to the user for interactive confirmation. Confirmed glyphs are saved as PNGs and appended to `words.json` with default padding (3, 3). The preview is written to `/tmp/wg_preview.png` (viewable in VS Code) since WSL has no display for `cv2.imshow`.

### Files
- New: `ocr.py`, `learn_word_glyphs.py`
- Modified: `font_template/words.json` (added `left_pad`/`right_pad` to all 34 entries)
- Unchanged for now: `ocr_template.py`, `extract_log.py`

## 2026-08-04 — Local chat backlog: the cheap pre-filter is scale-variant

### Prompt / Intent

In `DT Inqui - 2026-08-03`, 7 area casts (50 damage rows, all in the first
53 seconds) had no `source`. Their spells were present in `spell_log.json`
but all stamped with frame 3220 — the first local-chat frame ever harvested,
which carried a 19-line backlog spanning game times 22:44:51-22:45:24.
`_assign_spell_sources` matches damage to spells on frame equality, so none
of them could match. Rather than bridge on `game_time`, remove the backlog.

### Root cause

The cheap pre-filter in `harvest_video` skipped `process_frame` when
`np.mean(absdiff(gray_small, prev_small)) < 2.0`. A mean over the region is
diluted by the region's area, so the score measures how much of the panel is
already lit, not whether something changed. Tibia anchors chat at the bottom,
so a new line shifts the whole existing block up — changed pixels grow
linearly with the number of lines on screen. Measured per-frame scores for
local_chat (413x533, 41 lines, starts empty):

| frame | lines on screen | mean diff |
|-------|-----------------|-----------|
| 1216  | 1               | 0.47      |
| 2323  | 4               | 0.68      |
| 2587  | 7               | 1.06      |
| 2977  | 13              | 1.75      |
| 3113  | 15              | 1.94      |
| 3220  | 19              | 2.06 — first frame to pass |

`server_log` never showed the bug: at 906px wide and densely packed it
scores 11-18 on the same events.

### Key decisions

**Count moved pixels, don't average them**: the filter now counts pixels
whose grey value moved by more than `CHEAP_PIXEL_DELTA = 24`, and skips only
when fewer than `CHEAP_MIN_PIXELS = 20` did. A pixel count is an absolute
quantity — one new text line scores ~100 whatever the region's size or fill
level — where a mean is a fraction of the region.

**Threshold biased toward sensitivity**: a false positive costs one wasted
`process_frame` and is then rejected by `frames_differ`, which does the real
bg-subtracted, normalised, per-line comparison. A false negative silently
loses data, as it did here. 20 leaves a 5x margin under the smallest real
event and sits far above the observed noise floor (exactly 0 lit pixels on
all 3377 static frames sampled).

**Delta of 24 grey levels**: yellow chat text against the panel background is
a 100+ level swing; H.264 ringing on a static dark texture stays well under
24 even after 4x INTER_AREA downscaling.

### Result

Re-ran the full pipeline on `DT Inqui - 2026-08-03`. Local chat lines now
land on their true frames (2323 `exori gran`, 2449 `exori min`, 2587
`exori`, ...) instead of one frame-3220 dump. All 7 area casts attribute
themselves; unattributed rows 710 -> 660, and unattributed multi-creature
casts 7 -> 0. Every other damage row is byte-identical, total damage
unchanged at 3,033,842.

### Files
- Modified: `frame_harvesting.py`

---

## 2026-12-26 — Faster frame harvesting

### Problem

On a 2560x1440 recording the stage ran at about 370 frames/s and spent 25 ms of
CPU per frame. Each of the 8 workers let FFmpeg start a thread per core, every
frame was converted to BGR although about 90% were then rejected, and the
decoder on the graphics card sat unused.

### Key decisions

**Read the decoder's own planes** (`core/video.py`, PyAV): `cv2.VideoCapture`
always converts to BGR. The pre-filter now runs on luma, and only frames that
pass it are converted. Luma spans 16-235, so `CHEAP_PIXEL_DELTA` went 24 -> 20.

**Decode on the graphics card when it can**: 4 sessions saturate it. NV12 is
split to YUV420P before conversion; going straight to BGR rounds differently.
The check runs in its own process because PyAV aborts without a usable card.

**Fast paths for the two hot steps**: the 1/4 downscale trims to whole 4x4
blocks, and the background mask is applied by OpenCV instead of NumPy indexing.

### Result

Manifests and crops are byte-identical to the previous version on slices of
four recordings, on both decoders.

### Files
- New: `core/video.py`, `tests/test_harvest.py`
- Modified: `frame_harvesting.py`
