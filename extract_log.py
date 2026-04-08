"""
Dual-window log extraction pipeline.
Reads a video, detects changes in each chat region, OCRs the new content using
template-matching, and saves results to JSON files.

Two-phase approach:
  extract_frames (sequential): Single video pass, crop both regions simultaneously,
                               detect changes and overlaps, save crops to disk.
  ocr_frames     (parallel):  OCR each region's crops independently.

Usage:
    python extract_log.py <video_path>
    python extract_log.py <video_path> --calibration calibration.json
"""

import argparse
import json
import re
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import cpu_count
from pathlib import Path

import cv2
import numpy as np

from ocr_template import prepare_glyphs, load_word_glyphs, ocr_crop, load_bg_template, GAME_LINE_STRIDE

DIFF_SCALE = 4  # default downscale factor for frame diff (speed vs accuracy)
CONTINUATION_INDENT = 10  # px; first glyph at x > this → continuation line


def load_calibration(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def crop_region(frame: "cv2.Mat", region: dict) -> "cv2.Mat":
    r = region
    return frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]


def downscale_gray(crop: "cv2.Mat", scale: int = DIFF_SCALE) -> "cv2.Mat":
    """Convert BGR crop to small grayscale for fast diff comparison."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (gray.shape[1] // scale, gray.shape[0] // scale),
                      interpolation=cv2.INTER_AREA)


def frames_differ(a: "cv2.Mat", b: "cv2.Mat", threshold: float = 5.0) -> bool:
    """Check if two downscaled grayscale crops differ meaningfully."""
    diff = cv2.absdiff(a, b)
    mean_diff = np.mean(diff)
    return mean_diff > threshold


def frames_differ_fg(a: "cv2.Mat", b: "cv2.Mat", threshold: float = 5.0,
                     min_active: int = 10) -> bool:
    """Like frames_differ but for bg-subtracted foreground images.

    Computes mean diff only over pixels that are 'active' (text) in either
    frame, rather than the whole crop. This prevents sparse text (e.g. yellow
    chat lines) from being diluted by the large static background area.

    min_active: minimum number of active pixels required to trigger; guards
    against single-pixel noise causing false positives.
    """
    mask = (a > 0) | (b > 0)
    n = int(mask.sum())
    if n < min_active:
        return False
    diff = cv2.absdiff(a, b)
    return float(diff[mask].mean()) > threshold


def _binarize_for_overlap(gray: "cv2.Mat", bg_gray: "cv2.Mat | None") -> "cv2.Mat":
    """Return grayscale foreground for overlap detection.

    Subtracts the background and suppresses near-zero noise, but does NOT
    binarize. Comparing grayscale values avoids the all-or-nothing penalty
    of binary comparison, where edge pixels flickering due to video
    compression would contribute a full diff of 255.
    """
    BG_DIFF_THRESH = 30
    if bg_gray is not None:
        fg = cv2.absdiff(gray, bg_gray)
    else:
        fg = gray.copy()
    fg[fg <= BG_DIFF_THRESH] = 0
    return fg


def find_overlap(prev_gray: "cv2.Mat", curr_gray: "cv2.Mat",
                 bg_gray: "cv2.Mat | None" = None) -> int | None:
    """Find how many pixels the log scrolled up between two frames.

    Only tests shifts that are multiples of GAME_LINE_STRIDE since the log
    always scrolls by whole lines. Binarizes both crops so the comparison
    is on text pixels only.

    Returns the smallest shift whose similarity is within OVERLAP_WITHIN_PCT of
    the best score.  Preferring smaller shifts favours larger overlap windows
    (more evidence) over high scores achieved on only a few rows.
    """
    prev_bw = _binarize_for_overlap(prev_gray, bg_gray)
    curr_bw = _binarize_for_overlap(curr_gray, bg_gray)
    h = prev_bw.shape[0]

    scores: list[tuple[int, float]] = []  # (shift, similarity)

    for shift in range(GAME_LINE_STRIDE, h, GAME_LINE_STRIDE):
        prev_slice = prev_bw[shift:, :]
        curr_slice = curr_bw[:h - shift, :]

        # Only score on pixels that are text in either slice
        mask = (prev_slice > 0) | (curr_slice > 0)
        n = mask.sum()
        if n == 0:
            continue
        diff = cv2.absdiff(prev_slice, curr_slice)
        mean_diff = diff[mask].mean()
        similarity = 100.0 - (mean_diff / 255.0 * 100.0)
        scores.append((shift, similarity))

    if not scores:
        return None

    sorted_scores = sorted(scores, key=lambda x: -x[1])
    best_score = sorted_scores[0][1]
    best_shift = sorted_scores[0][0]

    # Full scroll: no meaningful overlap at any shift
    MIN_OVERLAP_SIMILARITY = 80.0
    if best_score < MIN_OVERLAP_SIMILARITY:
        return None

    OVERLAP_WITHIN_PCT = 2.0
    second_score = sorted_scores[1][1] if len(sorted_scores) > 1 else 0.0

    # Clear winner: best is 2%+ ahead of second — trust it directly
    if best_score - second_score >= OVERLAP_WITHIN_PCT:
        return best_shift

    # Ambiguous: multiple shifts within 2% of best — prefer smallest shift
    # (larger overlap window = more evidence, more trustworthy)
    qualifying = [shift for shift, sim in scores if sim >= best_score - OVERLAP_WITHIN_PCT]
    return min(qualifying)


def ocr_job(crop_bgr: np.ndarray, glyphs: list, bg=None, word_glyphs=None) -> list[tuple[str, int]]:
    """OCR a single crop (numpy array) using template matching."""
    if crop_bgr is None or crop_bgr.shape[0] < 3:
        return []
    return ocr_crop(crop_bgr, glyphs, bg, word_glyphs)


def format_timestamp(frame_number: int, fps: float) -> str:
    total_seconds = frame_number / fps
    minutes = int(total_seconds // 60)
    seconds = total_seconds % 60
    return f"{minutes:02d}:{seconds:05.2f}"


_GAME_TS_RE = re.compile(r'^\d{1,2}:\d{2}')


def assemble_entries(job_manifest: list, ocr_results: list,
                     join_continuations: bool = True) -> list[dict]:
    """Build log entry dicts, optionally stitching wrapped continuation lines.

    join_continuations=True  (server_log): lines starting with a game timestamp
        (HH:MM) are new entries; indented lines are appended to the previous entry.
    join_continuations=False (local_chat):  every non-empty line is a new entry
        (player chat has no game timestamp prefix).
    """
    entries = []
    for idx, entry in enumerate(job_manifest):
        frame_num, shift, timestamp, crop_path = entry["frame_number"], entry["shift"], entry["timestamp"], entry["crop_path"]
        lines = ocr_results[idx]
        status = "new" if shift is not None else "full"
        found_ts = False
        for line_num, (text, first_x) in enumerate(lines, start=1):
            text = text.strip()
            if not text:
                continue
            if join_continuations:
                # Determine if this is a continuation line
                if first_x == -1:
                    is_continuation = not _GAME_TS_RE.match(text)
                else:
                    is_continuation = first_x > CONTINUATION_INDENT
                if is_continuation:
                    if found_ts and entries:
                        entries[-1]["text"] += " " + text
                    # else: leading continuation in this crop — discard
                    continue
            found_ts = True
            entries.append({
                "timestamp": timestamp,
                "frame": frame_num,
                "line": line_num,
                "text": text,
                "status": status,
            })
    return entries


# ---------------------------------------------------------------------------
# Phase 1
# ---------------------------------------------------------------------------

def extract_frames(
    video_path: str,
    output_dir: Path,
    regions: dict[str, dict],
    bg_grays: dict[str, "np.ndarray | None"],
    start: float = 0,
    end: float | None = None,
    diff_threshold: float = 5.0,
    diff_thresholds: "dict[str, float] | None" = None,
    diff_scale: int = DIFF_SCALE,
    save_frames: bool = False,
) -> dict[str, list[tuple]]:
    """Scan video for log changes in all regions, saving crops to disk.

    Single video pass — all regions are cropped simultaneously per frame.
    Crops for region 'name' go to _crops_<name>/; manifests are saved there too.

    Skips scanning if all per-region manifests already exist.

    Returns {region_name: manifest} where manifest is
    [{"frame_number": int, "shift": int | None, "timestamp": str, "crop_path": str}, ...].
    """
    crops_dirs     = {name: output_dir / f"_crops_{name}" for name in regions}
    manifest_paths = {name: crops_dirs[name] / "_manifest.json" for name in regions}

    # Skip Phase 1 entirely if all manifests exist
    if all(d.exists() and p.exists()
           for d, p in zip(crops_dirs.values(), manifest_paths.values())):
        print("Phase 1: Skipping (all crops + manifests already exist)")
        manifests = {}
        for name, mp in manifest_paths.items():
            with open(mp) as f:
                manifests[name] = json.load(f)
        return manifests

    for cd in crops_dirs.values():
        cd.mkdir(parents=True, exist_ok=True)

    frames_dirs: dict[str, Path] = {}
    if save_frames:
        for name in regions:
            fd = output_dir / f"_frames_{name}"
            fd.mkdir(exist_ok=True)
            frames_dirs[name] = fd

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
    print(f"Processing frames {start_frame} to {end_frame} ({start:.0f}s to {end_frame / fps:.0f}s)")

    manifests        = {name: [] for name in regions}
    prev_crop_smalls = {name: None for name in regions}
    prev_crop_grays  = {name: None for name in regions}
    bg_smalls        = {name: None for name in regions}  # lazily downscaled bg per region

    frame_number = start_frame
    t_start      = time.time()

    print("Phase 1: Scanning for changes...")
    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        for name, region in regions.items():
            crop       = crop_region(frame, region)
            crop_small = downscale_gray(crop, diff_scale)
            bg_gray    = bg_grays.get(name)

            # Subtract background before diff so static UI pixels don't dilute the mean.
            # This is critical for regions where text is sparse (e.g. yellow local-chat
            # text whose mean diff over the whole crop stays below the threshold otherwise).
            if bg_gray is not None:
                if bg_smalls[name] is None:
                    bg_smalls[name] = cv2.resize(
                        bg_gray, (crop_small.shape[1], crop_small.shape[0]),
                        interpolation=cv2.INTER_AREA)
                crop_cmp = cv2.absdiff(crop_small, bg_smalls[name])
                crop_cmp[crop_cmp <= 30] = 0
            else:
                crop_cmp = crop_small

            region_threshold = (diff_thresholds or {}).get(name, diff_threshold)
            differ = frames_differ_fg if bg_gray is not None else frames_differ
            if prev_crop_smalls[name] is None or differ(crop_cmp, prev_crop_smalls[name], region_threshold):
                crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                h         = crop_gray.shape[0]

                shift = None
                if prev_crop_grays[name] is not None:
                    shift = find_overlap(prev_crop_grays[name], crop_gray, bg_gray)

                ocr_crop_img = crop[h - shift:, :] if shift is not None else crop

                timestamp = format_timestamp(frame_number, fps)
                crop_path = str(crops_dirs[name] / f"{frame_number:06d}.png")
                cv2.imwrite(crop_path, ocr_crop_img)
                manifests[name].append({"frame_number": frame_number, "shift": shift, "timestamp": timestamp, "crop_path": crop_path})

                if name in frames_dirs:
                    cv2.imwrite(str(frames_dirs[name] / f"{frame_number:06d}.png"), crop)

                prev_crop_grays[name] = crop_gray

            prev_crop_smalls[name] = crop_cmp

        frame_number += 1

        if frame_number % 3000 == 0:
            elapsed = time.time() - t_start
            pct     = (frame_number - start_frame) / (end_frame - start_frame) * 100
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
# Phase 2
# ---------------------------------------------------------------------------

def ocr_frames(
    manifest: list[tuple],
    glyphs: list,
    bg,
    word_glyphs: list | None = None,
    workers: int | None = None,
) -> tuple[list, list]:
    """OCR all crops from the manifest in parallel.

    Returns (manifest, ocr_results) for use by assemble_entries.
    """
    n_workers  = workers or cpu_count()
    total_jobs = len(manifest)
    print(f"  OCR on {total_jobs} crops across {n_workers} workers...")
    t_ocr = time.time()

    ocr_results = [None] * total_jobs
    completed   = 0

    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        futures = {}
        for idx, entry in enumerate(manifest):
            crop_path = entry["crop_path"]
            crop = cv2.imread(crop_path)
            futures[pool.submit(ocr_job, crop, glyphs, bg, word_glyphs)] = idx

        for future in as_completed(futures):
            idx = futures[future]
            ocr_results[idx] = future.result()
            completed += 1
            if completed % 50 == 0 or completed == total_jobs:
                elapsed = time.time() - t_ocr
                rate    = completed / elapsed if elapsed > 0 else 0
                eta     = (total_jobs - completed) / rate if rate > 0 else 0
                print(f"  OCR: {completed}/{total_jobs} ({completed * 100 // total_jobs}%) "
                      f"— {elapsed:.0f}s elapsed — ~{eta:.0f}s remaining")

    print(f"  OCR complete in {time.time() - t_ocr:.1f}s")
    return manifest, ocr_results


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# Map region name → output filename (server_log keeps "log.json" for compat
# with postprocess.py and analyse.py)
_OUTPUT_NAMES = {
    "server_log": "server_log.json",
    "local_chat": "local_chat.json",
}


def main():
    parser = argparse.ArgumentParser(description="Extract chat logs from gameplay video")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--calibration", default=None,
                        help="Calibration file (default: output/<video>/calibration.json, "
                             "then calibration.json)")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default: output/<video_name>/)")
    parser.add_argument("--start", type=float, default=0,
                        help="Start time in seconds (default: 0)")
    parser.add_argument("--end", type=float, default=None,
                        help="End time in seconds (default: end of video)")
    parser.add_argument("--clean", action="store_true",
                        help="Delete previous output directory before running")
    parser.add_argument("--diff-threshold", type=float, default=5.0,
                        help="Mean pixel difference threshold to trigger processing (default: 5.0)")
    parser.add_argument("--diff-scale", type=int, default=DIFF_SCALE,
                        help=f"Downscale factor for frame diff comparison "
                             f"(default: {DIFF_SCALE}; lower = more sensitive but slower)")
    parser.add_argument("--workers", type=int, default=None,
                        help="Number of OCR worker processes (default: cpu_count)")
    parser.add_argument("--save-frames", action="store_true",
                        help="Also save the full (pre-overlap) crops to _frames_<region>/")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    if args.clean and output_dir.exists():
        # Remove only the files produced by this script — preserve calibration.json and bg_*.png.
        for crops_dir in output_dir.glob("_crops_*"):
            shutil.rmtree(crops_dir)
        for fname in ("server_log.json", "local_chat.json"):
            p = output_dir / fname
            if p.exists():
                p.unlink()
        print(f"Cleaned OCR outputs in {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Calibration: explicit flag → per-video _calibration/ folder → root fallback
    if args.calibration:
        cal_path = args.calibration
    elif (output_dir / "_calibration" / "calibration.json").exists():
        cal_path = str(output_dir / "_calibration" / "calibration.json")
    else:
        cal_path = "calibration.json"
    print(f"Using calibration: {cal_path}")
    cal = load_calibration(cal_path)

    # Support both old format (server_log only) and new dual-window format
    regions = {k: cal[k] for k in ("local_chat", "server_log") if k in cal}
    if not regions:
        print("Error: calibration must contain at least a 'server_log' region")
        sys.exit(1)

    # Per-region background templates: prefer per-video bg_<name>.png, fall back to
    # the global bg_template.png for server_log, None for everything else.
    global_bg      = load_bg_template()
    global_bg_gray = cv2.cvtColor(global_bg, cv2.COLOR_BGR2GRAY)

    cal_dir = output_dir / "_calibration"
    bg_grays: dict[str, "np.ndarray | None"] = {}
    for name in regions:
        per_video_bg = cal_dir / f"bg_{name}.png"
        if per_video_bg.exists():
            img = cv2.imread(str(per_video_bg))
            bg_grays[name] = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            print(f"  bg template: {per_video_bg}")
        elif name == "server_log":
            bg_grays[name] = global_bg_gray
        else:
            bg_grays[name] = None

    print("Loading glyphs...")
    glyphs      = prepare_glyphs()
    word_glyphs = load_word_glyphs()

    t_start   = time.time()
    manifests = extract_frames(
        video_path=args.video,
        output_dir=output_dir,
        regions=regions,
        bg_grays=bg_grays,
        start=args.start,
        end=args.end,
        diff_threshold=args.diff_threshold,
        diff_thresholds={"local_chat": 3.5},
        diff_scale=args.diff_scale,
        save_frames=args.save_frames,
    )

    for name, manifest in manifests.items():
        print(f"\nPhase 2: {name}")
        per_video_bg_path = cal_dir / f"bg_{name}.png"
        if per_video_bg_path.exists():
            bg_for_ocr = cv2.imread(str(per_video_bg_path))
        elif name == "server_log":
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

        join = (name == "server_log")
        entries = assemble_entries(job_manifest, ocr_results, join_continuations=join)

        out_filename = _OUTPUT_NAMES.get(name, f"{name}.json")
        out_path     = output_dir / out_filename
        with open(out_path, "w") as f:
            json.dump(entries, f, indent=2)
        print(f"  {len(entries)} entries → {out_path}")

    total_elapsed = time.time() - t_start
    print(f"\nDone in {total_elapsed:.1f}s")


if __name__ == "__main__":
    main()
