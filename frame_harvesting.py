"""
Frame harvesting pipeline — replaces extract_log.extract_frames().

Scans a gameplay video for log changes using a true B&W binarization (threshold
128) and a two-stage, scale-invariant diff metric. Line positions are derived
once from a mod-13 analysis on the midpoint frame.

Usage (CLI drop-in for extract_log.py):
    python frame_harvesting.py <video_path>
    python frame_harvesting.py <video_path> --start 60 --end 300 --clean

The OCR phase (ocr_frames, assemble_entries) is still provided by extract_log.py.
"""

import argparse
import json
import logging
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from ocr_template import (
    remove_background,
    prepare_glyphs,
    load_word_glyphs,
    ocr_crop,
    load_bg_template,
    GAME_LINE_STRIDE,
    GLYPH_HEIGHT,
)

# ---------------------------------------------------------------------------
# Tuneable constants
# ---------------------------------------------------------------------------

# Diff threshold — tuned via interactive investigation (see dev_log.md).
DIFF_THRESHOLD: float = 0.10   # bottom-line score at or above this → change detected

# avg lit pixels per phase below this → treat as a gap row
NEAR_ZERO_THRESH: float = 1.0

BINARIZE_THRESHOLD: int = 128    # pixels > this → 255 (on), else 0 (off)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data structure
# ---------------------------------------------------------------------------

@dataclass
class LineMap:
    """Fixed-position text-line layout for a calibrated region."""
    line_ys: list[int]       # y of the first (top) pixel of each text line in the crop
    line_start_phase: int    # y % GAME_LINE_STRIDE where lines begin
    crop_height: int
    crop_width: int

    @property
    def n_lines(self) -> int:
        return len(self.line_ys)

    def bottom_line_idx(self) -> int:
        return len(self.line_ys) - 1


# ---------------------------------------------------------------------------
# Step 1: Frame processing
# ---------------------------------------------------------------------------

def process_frame(crop_bgr: np.ndarray, bg_bgr: np.ndarray) -> np.ndarray:
    """Convert a BGR crop to true B&W: bg-subtract → grayscale → threshold 128.

    All diff and line logic in this module operates exclusively on the
    uint8 {0, 255} array returned here.
    """
    no_bg = remove_background(crop_bgr, bg_bgr)
    gray  = cv2.cvtColor(no_bg, cv2.COLOR_BGR2GRAY)
    return np.where(gray > BINARIZE_THRESHOLD, 255, 0).astype(np.uint8)


# ---------------------------------------------------------------------------
# Step 2: Line finding
# ---------------------------------------------------------------------------

def _derive_line_start(zero_phases: list[int], avg_by_phase: np.ndarray) -> int:
    """Given the gap phases, return the phase where text lines begin."""
    return int((max(zero_phases) + 1) % GAME_LINE_STRIDE)


def _find_zero_phases(avg_by_phase: np.ndarray, thresh: float) -> list[int]:
    return [p for p in range(GAME_LINE_STRIDE) if avg_by_phase[p] < thresh]


def _read_frame_near(video_path: str, target: int, radius: int = 50) -> np.ndarray | None:
    """Try to read a frame at target, then try ±radius offsets."""
    cap = cv2.VideoCapture(video_path)
    candidates = [target] + [target + d for d in range(1, radius + 1) for d in (d, -d)]
    frame = None
    for idx in candidates:
        if idx < 0:
            continue
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, f = cap.read()
        if ret:
            frame = f
            break
    cap.release()
    return frame


def find_lines(
    frame: np.ndarray,
    region: dict,
    bg_bgr: np.ndarray,
    debug_dir: Path | None = None,
    region_name: str = "region",
) -> LineMap:
    """Determine fixed text-line positions in a calibrated region.

    Args:
        frame: Full BGR video frame (e.g. midpoint frame of the video).

    Uses mod-GAME_LINE_STRIDE analysis: the two phases with near-zero average
    lit-pixel count are the 2-px gap rows between text lines.

    Saves a debug PNG (processed frame with line boundaries drawn in light
    blue) to debug_dir if provided.
    """
    r        = region
    crop_bgr = frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]
    bw       = process_frame(crop_bgr, bg_bgr)
    H, W     = bw.shape

    lit_per_row  = (bw > 0).sum(axis=1)
    avg_by_phase = np.array([lit_per_row[p::GAME_LINE_STRIDE].mean()
                              for p in range(GAME_LINE_STRIDE)])

    zero_phases = _find_zero_phases(avg_by_phase, NEAR_ZERO_THRESH)

    if len(zero_phases) == 2:
        line_start_phase = _derive_line_start(zero_phases, avg_by_phase)
        log.info(f"[{region_name}] gap phases: {zero_phases}, line_start_phase: {line_start_phase}")

    elif len(zero_phases) in (0, 1):
        # Midpoint frame may be unusually text-dense — relax threshold
        relaxed = NEAR_ZERO_THRESH * 3
        zero_phases = _find_zero_phases(avg_by_phase, relaxed)
        if len(zero_phases) >= 2:
            zero_phases = sorted(zero_phases)[:2]
            line_start_phase = _derive_line_start(zero_phases, avg_by_phase)
            log.warning(f"[{region_name}] Only {len(_find_zero_phases(avg_by_phase, NEAR_ZERO_THRESH))} "
                        f"gap phases at thresh {NEAR_ZERO_THRESH}; relaxed to {relaxed} → "
                        f"gap phases {zero_phases}, line_start_phase {line_start_phase}")
        else:
            line_start_phase = 0
            log.error(f"[{region_name}] Could not identify gap phases. avg_by_phase={avg_by_phase.tolist()}. "
                      f"Defaulting line_start_phase=0.")

    elif len(zero_phases) in (3, 4):
        # Frame nearly empty — use two lowest-average phases
        sorted_phases = sorted(range(GAME_LINE_STRIDE), key=lambda p: avg_by_phase[p])
        zero_phases   = sorted_phases[:2]
        line_start_phase = _derive_line_start(zero_phases, avg_by_phase)
        log.warning(f"[{region_name}] {len(zero_phases)} near-zero phases found; "
                    f"using two lowest: {zero_phases}, line_start_phase: {line_start_phase}")

    else:  # 5+
        # Frame is nearly blank — use two lowest-average phases and warn
        sorted_phases    = sorted(range(GAME_LINE_STRIDE), key=lambda p: avg_by_phase[p])
        zero_phases      = sorted_phases[:2]
        line_start_phase = _derive_line_start(zero_phases, avg_by_phase)
        log.warning(f"[{region_name}] {len(_find_zero_phases(avg_by_phase, NEAR_ZERO_THRESH))} near-zero phases "
                    f"— frame may be mostly blank. Using two lowest: {zero_phases}, "
                    f"line_start_phase: {line_start_phase}. Consider passing a busier frame.")

    line_ys = [y for y in range(H) if y % GAME_LINE_STRIDE == line_start_phase]

    # Debug PNG: draw light blue rows at top and bottom of each line
    if debug_dir is not None:
        debug_dir.mkdir(parents=True, exist_ok=True)
        vis = cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)
        light_blue = (230, 216, 173)  # BGR
        for y in line_ys:
            vis[y, :] = light_blue
            bottom    = min(y + GLYPH_HEIGHT - 1, H - 1)
            vis[bottom, :] = light_blue
        cv2.imwrite(str(debug_dir / f"linemap_{region_name}.png"), vis)

    line_map = LineMap(line_ys=line_ys, line_start_phase=line_start_phase,
                       crop_height=H, crop_width=W)
    log.info(f"[{region_name}] {line_map.n_lines} lines, phase {line_start_phase}")
    return line_map


def get_nth_line(bw: np.ndarray, line_map: LineMap, n: int) -> np.ndarray:
    """Extract the nth text-line crop (up to GLYPH_HEIGHT rows tall).

    Callers should check that the result has at least 3 rows before using
    it for matching (partial lines at crop edges may be shorter).
    """
    y = line_map.line_ys[n]
    return bw[y : min(y + GLYPH_HEIGHT, bw.shape[0]), :]


# ---------------------------------------------------------------------------
# Step 3: Frame diffing
# ---------------------------------------------------------------------------

def frame_diff_score(a: np.ndarray, b: np.ndarray) -> float:
    """Scale-invariant diff between two B&W crops of the same shape.

    Returns (lit pixels in absdiff) / (avg lit pixels in a and b).
    Gives 0.0 when both frames are dark, avoiding division-by-zero.
    """
    diff_lit = int((cv2.absdiff(a, b) > 0).sum())
    avg_lit  = ((a > 0).sum() + (b > 0).sum()) / 2.0
    return diff_lit / avg_lit if avg_lit > 0 else 0.0


def frames_differ(
    prev_bw: np.ndarray,
    curr_bw: np.ndarray,
    line_map: LineMap,
    threshold: float = DIFF_THRESHOLD,
) -> bool:
    """Detect change by comparing the bottom text line of two processed frames.

    Uses a scale-invariant score: differing lit pixels / avg lit pixels.
    Score >= threshold → change detected.
    """
    n         = line_map.bottom_line_idx()
    prev_line = get_nth_line(prev_bw, line_map, n)
    curr_line = get_nth_line(curr_bw, line_map, n)
    if prev_line.shape[0] < 3 or curr_line.shape[0] < 3:
        return False
    return frame_diff_score(prev_line, curr_line) >= threshold


# ---------------------------------------------------------------------------
# Step 4: harvest_video  (implemented after threshold investigation)
# ---------------------------------------------------------------------------

def harvest_video(
    video_path: str,
    output_dir: Path,
    regions: dict[str, dict],
    bg_bgrs: dict[str, np.ndarray],
    start: float = 0.0,
    end: float | None = None,
    threshold: float = DIFF_THRESHOLD,
) -> dict[str, list[tuple]]:
    """Scan video for log changes in all regions, saving crops to disk.

    Returns {region_name: manifest} where each manifest entry is:
        (frame_number: int, shift: int | None, timestamp: str, crop_path: str)

    Compatible with extract_log.ocr_frames() and extract_log.assemble_entries().
    """
    from extract_log import find_overlap, format_timestamp  # TODO: move here when extract_log is retired

    crops_dirs     = {name: output_dir / f"_crops_{name}" for name in regions}
    manifest_paths = {name: crops_dirs[name] / "manifest.json" for name in regions}
    debug_dir      = output_dir / "_debug_harvest"

    # Early-exit if all manifests already exist
    if all(p.exists() for p in manifest_paths.values()):
        print("Phase 1: Skipping (all manifests already exist)")
        manifests = {}
        for name, mp in manifest_paths.items():
            with open(mp) as f:
                manifests[name] = [tuple(e) for e in json.load(f)]
        return manifests

    for cd in crops_dirs.values():
        cd.mkdir(parents=True, exist_ok=True)

    # Read midpoint frame once, then build line maps for all regions
    print("Phase 1: Detecting line positions...")
    cap_tmp      = cv2.VideoCapture(video_path)
    total_frames_tmp = int(cap_tmp.get(cv2.CAP_PROP_FRAME_COUNT))
    mid          = total_frames_tmp // 2
    cap_tmp.set(cv2.CAP_PROP_POS_FRAMES, mid)
    ret_mid, mid_frame = cap_tmp.read()
    cap_tmp.release()
    if not ret_mid:
        mid_frame = _read_frame_near(video_path, mid)
    if mid_frame is None:
        print(f"Error: could not read midpoint frame ({mid})")
        sys.exit(1)

    line_maps: dict[str, LineMap] = {}
    for name, region in regions.items():
        lm = find_lines(mid_frame, region, bg_bgrs[name],
                        debug_dir=debug_dir, region_name=name)
        line_maps[name] = lm
        print(f"  {name}: {lm.n_lines} lines, phase {lm.line_start_phase}")

    # Pre-compute grayscale backgrounds for find_overlap
    bg_grays = {
        name: cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY)
        for name, bg in bg_bgrs.items()
    }

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: cannot open video '{video_path}'")
        sys.exit(1)

    fps          = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"Video: {total_frames} frames at {fps:.1f} fps ({total_frames / fps:.1f}s)")

    start_frame = int(start * fps)
    end_frame   = int(end * fps) if end is not None else total_frames
    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    print(f"Processing frames {start_frame}–{end_frame} ({start:.0f}s–{end_frame / fps:.0f}s)")
    print("Phase 1: Scanning for changes...")

    manifests  = {name: [] for name in regions}
    prev_bw    = {name: None for name in regions}
    prev_gray  = {name: None for name in regions}

    frame_number = start_frame
    t_start      = time.time()

    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        for name, region in regions.items():
            r        = region
            crop_bgr = frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]
            bw       = process_frame(crop_bgr, bg_bgrs[name])

            if prev_bw[name] is None or frames_differ(
                prev_bw[name], bw, line_maps[name], threshold
            ):
                crop_gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)

                shift = None
                if prev_gray[name] is not None:
                    shift = find_overlap(prev_gray[name], crop_gray, bg_grays[name])

                crop_to_save = crop_bgr[crop_bgr.shape[0] - shift:, :] if shift is not None else crop_bgr
                crop_path    = str(crops_dirs[name] / f"{frame_number:06d}.png")
                cv2.imwrite(crop_path, crop_to_save)

                timestamp = format_timestamp(frame_number, fps)
                manifests[name].append((frame_number, shift, timestamp, crop_path))

                prev_gray[name] = crop_gray

            prev_bw[name] = bw

        frame_number += 1

        if frame_number % 3000 == 0:
            elapsed = time.time() - t_start
            pct     = (frame_number - start_frame) / max(1, end_frame - start_frame) * 100
            counts  = ", ".join(f"{n}: {len(manifests[n])}" for n in regions)
            print(f"  {pct:.0f}% ({frame_number}/{end_frame}) — {counts} — {elapsed:.1f}s")

    cap.release()
    elapsed = time.time() - t_start
    counts  = ", ".join(f"{n}: {len(manifests[n])}" for n in regions)
    print(f"  Scan complete: {counts} in {elapsed:.1f}s")

    for name, mp in manifest_paths.items():
        with open(mp, "w") as f:
            json.dump(manifests[name], f)

    return manifests


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

_OUTPUT_NAMES = {
    "server_log": "server_log.json",
    "local_chat":  "local_chat.json",
}


def main():
    from extract_log import (
        load_calibration, ocr_frames, assemble_entries,
    )

    parser = argparse.ArgumentParser(description="Harvest changed frames from gameplay video")
    parser.add_argument("video")
    parser.add_argument("--calibration", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--end",   type=float, default=None)
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--diff-threshold", type=float, default=DIFF_THRESHOLD)
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name

    if args.clean and output_dir.exists():
        for crops_dir in output_dir.glob("_crops_*"):
            shutil.rmtree(crops_dir)
        debug_dir = output_dir / "_debug_harvest"
        if debug_dir.exists():
            shutil.rmtree(debug_dir)
        for fname in _OUTPUT_NAMES.values():
            p = output_dir / fname
            if p.exists():
                p.unlink()
        print(f"Cleaned outputs in {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.calibration:
        cal_path = args.calibration
    elif (output_dir / "_calibration" / "calibration.json").exists():
        cal_path = str(output_dir / "_calibration" / "calibration.json")
    else:
        cal_path = "calibration.json"
    print(f"Using calibration: {cal_path}")
    cal = load_calibration(cal_path)

    regions = {k: cal[k] for k in ("local_chat", "server_log") if k in cal}
    if not regions:
        print("Error: calibration must contain 'server_log' and/or 'local_chat'")
        sys.exit(1)

    cal_dir  = output_dir / "_calibration"
    global_bg = load_bg_template()

    bg_bgrs: dict[str, np.ndarray] = {}
    for name in regions:
        per_video = cal_dir / f"bg_{name}.png"
        if per_video.exists():
            bg_bgrs[name] = cv2.imread(str(per_video))
            print(f"  bg template: {per_video}")
        elif name == "server_log" and global_bg is not None:
            bg_bgrs[name] = global_bg
        else:
            # Fallback: blank background (no subtraction effect)
            r = regions[name]
            bg_bgrs[name] = np.zeros((r["h"], r["w"], 3), dtype=np.uint8)

    print("Loading glyphs...")
    glyphs      = prepare_glyphs()
    word_glyphs = load_word_glyphs()

    t_start   = time.time()
    manifests = harvest_video(
        video_path=args.video,
        output_dir=output_dir,
        regions=regions,
        bg_bgrs=bg_bgrs,
        start=args.start,
        end=args.end,
        threshold=args.diff_threshold,
    )

    for name, manifest in manifests.items():
        print(f"\nPhase 2: {name}")
        per_video_bg_path = cal_dir / f"bg_{name}.png"
        if per_video_bg_path.exists():
            bg_for_ocr = cv2.imread(str(per_video_bg_path))
        elif name == "server_log" and global_bg is not None:
            bg_for_ocr = global_bg
        else:
            bg_for_ocr = None

        job_manifest, ocr_results = ocr_frames(
            manifest=manifest,
            glyphs=glyphs,
            bg=bg_for_ocr,
            word_glyphs=word_glyphs,
            workers=args.workers,
        )

        join    = (name == "server_log")
        entries = assemble_entries(job_manifest, ocr_results, join_continuations=join)

        out_path = output_dir / _OUTPUT_NAMES.get(name, f"{name}.json")
        with open(out_path, "w") as f:
            json.dump(entries, f, indent=2)
        print(f"  {len(entries)} entries → {out_path}")

    print(f"\nDone in {time.time() - t_start:.1f}s")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    main()
