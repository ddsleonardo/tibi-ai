"""
Server Log extraction pipeline.
Reads a video, detects changes in the Server Log region, OCRs the new
region using template-matching, and saves results to a JSON file.

Two-phase approach:
  Phase 1 (sequential): Scan video, detect changes, save crops to disk.
  Phase 2 (parallel):   OCR all saved crops across multiple workers.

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

from ocr_template import prepare_glyphs, ocr_crop, load_bg_template

DIFF_SCALE = 4  # downscale factor for frame diff (speed vs accuracy)


def load_calibration(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def crop_region(frame: "cv2.Mat", region: dict) -> "cv2.Mat":
    r = region
    return frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]


def downscale_gray(crop: "cv2.Mat") -> "cv2.Mat":
    """Convert BGR crop to small grayscale for fast diff comparison."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (gray.shape[1] // DIFF_SCALE, gray.shape[0] // DIFF_SCALE),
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

    Binarizes both crops (background-subtracted then brightness-thresholded)
    so the comparison is on text pixels only, preventing uniform background
    regions from inflating scores for incorrect shifts.

    Returns the shift in pixels, or None if no clear winner is found.
    """
    prev_bw = _binarize_for_overlap(prev_gray, bg_gray)
    curr_bw = _binarize_for_overlap(curr_gray, bg_gray)
    h = prev_bw.shape[0]

    best_shift = None
    best_score = -1.0
    second_score = -1.0

    edge = 5  # ignore shifts within 5px of either edge
    for shift in range(edge, h - edge):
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

        if similarity > best_score:
            second_score = best_score
            best_score = similarity
            best_shift = shift
        elif similarity > second_score:
            second_score = similarity

    if best_shift is None:
        return None

    # The best must be clearly better than the second best
    gap = best_score - second_score
    if gap < 1.0:
        return None

    return best_shift


def ocr_job(png_path: str, glyphs: list, bg=None) -> list[str]:
    """OCR a single crop from disk using template matching."""
    crop = cv2.imread(png_path)
    if crop is None or crop.shape[0] < 3:
        return []
    return ocr_crop(crop, glyphs, bg)


def format_timestamp(frame_number: int, fps: float) -> str:
    total_seconds = frame_number / fps
    minutes = int(total_seconds // 60)
    seconds = total_seconds % 60
    return f"{minutes:02d}:{seconds:05.2f}"


_GAME_TS_RE = re.compile(r'^\d{1,2}:\d{2}')


def assemble_entries(job_manifest: list, ocr_results: list) -> list[dict]:
    """Build log entry dicts, stitching wrapped continuation lines.

    A line that does not start with a game timestamp (HH:MM) is a visual
    wrap of the previous line — it is appended to that entry's text rather
    than creating a new entry.
    """
    entries = []
    for idx, (frame_num, shift, timestamp, crop_path) in enumerate(job_manifest):
        lines = ocr_results[idx]
        status = "new" if shift is not None else "full"
        found_ts = False
        for line_num, text in enumerate(lines, start=1):
            text = text.strip()
            if not text:
                continue
            if not _GAME_TS_RE.match(text):
                if found_ts and entries:
                    # Continuation of previous line — stitch it on
                    entries[-1]["text"] += " " + text
                # else: leading non-timestamp line in this crop — discard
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
    parser.add_argument("--debug", action="store_true",
                        help="Save every changed frame as a snapshot")
    parser.add_argument("--diff-threshold", type=float, default=5.0,
                        help="Mean pixel difference threshold to trigger processing (default: 5.0)")
    parser.add_argument("--workers", type=int, default=None,
                        help="Number of OCR worker processes (default: cpu_count)")
    args = parser.parse_args()

    # Derive output directory from video filename
    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    if args.clean and output_dir.exists():
        shutil.rmtree(output_dir)
        print(f"Cleaned {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Temp directory for OCR crops (cleaned up at the end)
    crops_dir = output_dir / "_crops"
    manifest_path = crops_dir / "manifest.json"
    skip_phase1 = crops_dir.exists() and manifest_path.exists()

    # Load calibration
    cal = load_calibration(args.calibration)
    log_region = cal["server_log"]

    # Load glyphs and background template once
    print("Loading glyphs...")
    glyphs = prepare_glyphs()
    bg = load_bg_template()
    bg_gray = cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY)

    # Open video
    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        print(f"Error: cannot open video '{args.video}'")
        sys.exit(1)

    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"Video: {total_frames} frames at {fps:.1f} fps ({total_frames / fps:.1f}s)")

    # Apply start/end time limits
    start_frame = int(args.start * fps)
    end_frame = int(args.end * fps) if args.end is not None else total_frames

    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    print(f"Processing frames {start_frame} to {end_frame} ({args.start:.0f}s to {(end_frame / fps):.0f}s)")

    # Debug: save snapshots of every changed frame
    debug_dir = None
    if args.debug:
        debug_dir = output_dir / "debug_frames"
        debug_dir.mkdir(exist_ok=True)

    # ── Phase 1: Scan frames, detect changes, save crops to disk ──
    t_start = time.time()

    if skip_phase1:
        print("Phase 1: Skipping (crops + manifest already exist)")
        with open(manifest_path) as f:
            job_manifest = [tuple(entry) for entry in json.load(f)]
        cap.release()
        scan_elapsed = 0.0
    else:
        crops_dir.mkdir(parents=True, exist_ok=True)
        # Each job: (frame_number, shift, timestamp, crop_path)
        job_manifest = []
        prev_crop_small = None   # downscaled grayscale for fast diff
        prev_crop_gray = None    # full-res grayscale for overlap (only on changed frames)
        frame_number = start_frame

        print("Phase 1: Scanning for changes...")
        while frame_number < end_frame:
            ret, frame = cap.read()
            if not ret:
                break

            crop = crop_region(frame, log_region)
            crop_small = downscale_gray(crop)

            if prev_crop_small is None or frames_differ(crop_small, prev_crop_small, args.diff_threshold):
                # Change detected — compute full-res grayscale for overlap
                crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                h = crop_gray.shape[0]

                shift = None
                if prev_crop_gray is not None:
                    shift = find_overlap(prev_crop_gray, crop_gray, bg_gray)

                if shift is not None:
                    ocr_crop_img = crop[h - shift:, :]
                else:
                    ocr_crop_img = crop

                timestamp = format_timestamp(frame_number, fps)
                crop_path = str(crops_dir / f"{frame_number:06d}.png")
                cv2.imwrite(crop_path, ocr_crop_img)

                job_manifest.append((frame_number, shift, timestamp, crop_path))

                if debug_dir is not None:
                    cv2.imwrite(str(debug_dir / f"frame_{frame_number:06d}.png"), crop)

                prev_crop_gray = crop_gray
            else:
                prev_crop_gray = None

            prev_crop_small = crop_small
            frame_number += 1

            if frame_number % 3000 == 0:
                elapsed = time.time() - t_start
                pct = (frame_number - start_frame) / (end_frame - start_frame) * 100
                print(f"  {pct:.0f}% ({frame_number}/{end_frame}) — {len(job_manifest)} changes — {elapsed:.1f}s")

        cap.release()
        scan_elapsed = time.time() - t_start
        print(f"  Scan complete: {len(job_manifest)} changes in {scan_elapsed:.1f}s")

        # Save manifest so Phase 2 can be re-run without re-scanning
        with open(manifest_path, "w") as f:
            json.dump(job_manifest, f)

    # ── Phase 2: Parallel OCR from disk ──
    n_workers = args.workers or cpu_count()
    total_jobs = len(job_manifest)
    print(f"Phase 2: OCR on {total_jobs} crops across {n_workers} workers...")
    t_ocr = time.time()

    ocr_results = [None] * total_jobs
    completed = 0

    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        futures = {}
        for idx, (frame_num, shift, timestamp, crop_path) in enumerate(job_manifest):
            future = pool.submit(ocr_job, crop_path, glyphs, bg)
            futures[future] = idx

        for future in as_completed(futures):
            idx = futures[future]
            ocr_results[idx] = future.result()
            completed += 1
            if completed % 50 == 0 or completed == total_jobs:
                elapsed = time.time() - t_ocr
                rate = completed / elapsed if elapsed > 0 else 0
                eta = (total_jobs - completed) / rate if rate > 0 else 0
                print(f"  OCR: {completed}/{total_jobs} ({completed*100//total_jobs}%) — {elapsed:.0f}s elapsed — ~{eta:.0f}s remaining")

    ocr_elapsed = time.time() - t_ocr
    print(f"  OCR complete in {ocr_elapsed:.1f}s")

    # Clean up temp crops
    shutil.rmtree(crops_dir)

    # ── Assemble results ──
    log_entries = assemble_entries(job_manifest, ocr_results)

    # Save output
    output_path = output_dir / "log.json"
    with open(output_path, "w") as f:
        json.dump(log_entries, f, indent=2)

    total_elapsed = time.time() - t_start
    print(f"\nDone in {total_elapsed:.1f}s (scan: {scan_elapsed:.1f}s, OCR: {ocr_elapsed:.1f}s)")
    print(f"{len(log_entries)} log entries from {total_jobs} OCR calls.")
    print(f"Output saved to {output_path}")


if __name__ == "__main__":
    main()
