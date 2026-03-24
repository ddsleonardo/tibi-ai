"""
Server Log extraction pipeline.
Reads a video, detects changes in the Server Log region, OCRs the new
region using template-matching, and saves results to a JSON file.

Two-phase approach:
  extract_frames (sequential): Scan video, detect changes, save full crops to disk.
  ocr_frames     (parallel):   Detect overlap between consecutive crops, OCR new content.

Usage:
    python extract_log.py <video_path> [--calibration calibration.json]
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


def _binarize_for_overlap(gray: "cv2.Mat", bg_gray: "cv2.Mat | None") -> "cv2.Mat":
    """Binarize a grayscale crop for overlap detection.

    Mirrors the OCR binarization: subtract background then threshold on
    brightness, yielding a clean binary image of text pixels only.
    """
    BG_DIFF_THRESH = 30
    BRIGHTNESS_THRESH = 80
    if bg_gray is not None:
        fg = cv2.absdiff(gray, bg_gray)
        fg[fg <= BG_DIFF_THRESH] = 0
        _, bw = cv2.threshold(fg, BRIGHTNESS_THRESH, 255, cv2.THRESH_BINARY)
    else:
        _, bw = cv2.threshold(gray, BRIGHTNESS_THRESH, 255, cv2.THRESH_BINARY)
    return bw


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
    MIN_OVERLAP_SIMILARITY = 90.0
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


def assemble_entries(job_manifest: list, ocr_results: list) -> list[dict]:
    """Build log entry dicts, stitching wrapped continuation lines.

    A continuation line is identified by the x-position of its first glyph:
    new messages always start with a timestamp at x ≈ 0, while wrapped lines
    are indented (first_x > CONTINUATION_INDENT). Falls back to the timestamp
    regex when first_x is unavailable (-1).
    """
    entries = []
    for idx, (frame_num, shift, timestamp, crop_path) in enumerate(job_manifest):
        lines = ocr_results[idx]
        status = "new" if shift is not None else "full"
        found_ts = False
        for line_num, (text, first_x) in enumerate(lines, start=1):
            text = text.strip()
            if not text:
                continue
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
    calibration_path: str = "calibration.json",
    start: float = 0,
    end: float | None = None,
    diff_threshold: float = 5.0,
    diff_scale: int = DIFF_SCALE,
    save_frames: bool = False,
) -> list[tuple]:
    """Scan video for log changes, detect overlap, and save crops to disk.

    Skips scanning if _crops/manifest.json already exists.

    When save_frames=True, the full (pre-overlap) crop is also saved to
    _frames/{frame:06d}.png alongside the overlap-cropped version.

    Returns manifest: [(frame_number, shift, timestamp, crop_path), ...]
    """
    crops_dir = output_dir / "_crops"
    manifest_path = crops_dir / "manifest.json"

    if crops_dir.exists() and manifest_path.exists():
        print("Phase 1: Skipping (crops + manifest already exist)")
        with open(manifest_path) as f:
            return [tuple(entry) for entry in json.load(f)]

    crops_dir.mkdir(parents=True, exist_ok=True)

    frames_dir = None
    if save_frames:
        frames_dir = output_dir / "_frames"
        frames_dir.mkdir(exist_ok=True)

    cal = load_calibration(calibration_path)
    log_region = cal["server_log"]

    bg = load_bg_template()
    bg_gray = cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: cannot open video '{video_path}'")
        sys.exit(1)

    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"Video: {total_frames} frames at {fps:.1f} fps ({total_frames / fps:.1f}s)")

    start_frame = int(start * fps)
    end_frame = int(end * fps) if end is not None else total_frames
    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    print(f"Processing frames {start_frame} to {end_frame} ({start:.0f}s to {end_frame / fps:.0f}s)")

    manifest = []
    prev_crop_small = None
    prev_crop_gray = None
    frame_number = start_frame
    t_start = time.time()

    print("Phase 1: Scanning for changes...")
    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        crop = crop_region(frame, log_region)
        crop_small = downscale_gray(crop, diff_scale)

        if prev_crop_small is None or frames_differ(crop_small, prev_crop_small, diff_threshold):
            crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            h = crop_gray.shape[0]

            shift = None
            if prev_crop_gray is not None:
                shift = find_overlap(prev_crop_gray, crop_gray, bg_gray)

            ocr_crop_img = crop[h - shift:, :] if shift is not None else crop

            timestamp = format_timestamp(frame_number, fps)
            crop_path = str(crops_dir / f"{frame_number:06d}.png")
            cv2.imwrite(crop_path, ocr_crop_img)
            manifest.append((frame_number, shift, timestamp, crop_path))

            if frames_dir is not None:
                cv2.imwrite(str(frames_dir / f"{frame_number:06d}.png"), crop)

            prev_crop_gray = crop_gray

        prev_crop_small = crop_small
        frame_number += 1

        if frame_number % 3000 == 0:
            elapsed = time.time() - t_start
            pct = (frame_number - start_frame) / (end_frame - start_frame) * 100
            print(f"  {pct:.0f}% ({frame_number}/{end_frame}) — {len(manifest)} changes — {elapsed:.1f}s")

    cap.release()
    elapsed = time.time() - t_start
    print(f"  Scan complete: {len(manifest)} changes in {elapsed:.1f}s")

    with open(manifest_path, "w") as f:
        json.dump(manifest, f)

    return manifest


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
    n_workers = workers or cpu_count()
    total_jobs = len(manifest)
    print(f"Phase 2: OCR on {total_jobs} crops across {n_workers} workers...")
    t_ocr = time.time()

    ocr_results = [None] * total_jobs
    completed = 0

    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        futures = {}
        for idx, (*_, crop_path) in enumerate(manifest):
            crop = cv2.imread(crop_path)
            futures[pool.submit(ocr_job, crop, glyphs, bg, word_glyphs)] = idx

        for future in as_completed(futures):
            idx = futures[future]
            ocr_results[idx] = future.result()
            completed += 1
            if completed % 50 == 0 or completed == total_jobs:
                elapsed = time.time() - t_ocr
                rate = completed / elapsed if elapsed > 0 else 0
                eta = (total_jobs - completed) / rate if rate > 0 else 0
                print(f"  OCR: {completed}/{total_jobs} ({completed * 100 // total_jobs}%) "
                      f"— {elapsed:.0f}s elapsed — ~{eta:.0f}s remaining")

    print(f"  OCR complete in {time.time() - t_ocr:.1f}s")
    return manifest, ocr_results


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Extract Server Log from gameplay video")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--calibration", default="calibration.json", help="Calibration file")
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
                        help=f"Downscale factor for frame diff comparison (default: {DIFF_SCALE}; lower = more sensitive but slower)")
    parser.add_argument("--workers", type=int, default=None,
                        help="Number of OCR worker processes (default: cpu_count)")
    parser.add_argument("--save-frames", action="store_true",
                        help="Also save the full (pre-overlap) crops to _frames/")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    if args.clean and output_dir.exists():
        shutil.rmtree(output_dir)
        print(f"Cleaned {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    print("Loading glyphs...")
    glyphs = prepare_glyphs()
    bg = load_bg_template()
    word_glyphs = load_word_glyphs()

    t_start = time.time()

    manifest = extract_frames(
        video_path=args.video,
        output_dir=output_dir,
        calibration_path=args.calibration,
        start=args.start,
        end=args.end,
        diff_threshold=args.diff_threshold,
        diff_scale=args.diff_scale,
        save_frames=args.save_frames,
    )

    job_manifest, ocr_results = ocr_frames(
        manifest=manifest,
        glyphs=glyphs,
        bg=bg,
        word_glyphs=word_glyphs,
        workers=args.workers,
    )

    log_entries = assemble_entries(job_manifest, ocr_results)

    output_path = output_dir / "log.json"
    with open(output_path, "w") as f:
        json.dump(log_entries, f, indent=2)

    total_elapsed = time.time() - t_start
    print(f"\nDone in {total_elapsed:.1f}s")
    print(f"{len(log_entries)} log entries from {len(job_manifest)} OCR calls.")
    print(f"Output saved to {output_path}")


if __name__ == "__main__":
    main()
