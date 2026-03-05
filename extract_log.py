"""
Server Log extraction pipeline.
Reads a video, detects changes in the Server Log region, OCRs the new
region, and saves results to a JSON file.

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
import pytesseract


# Resolve tessdata_best path at module level (relative to this script)
_TESSDATA_DIR = str(Path(__file__).parent / "tessdata_best")


def load_calibration(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def crop_region(frame: "cv2.Mat", region: dict) -> "cv2.Mat":
    r = region
    return frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]


def frames_differ(a: "cv2.Mat", b: "cv2.Mat", threshold: float = 5.0) -> bool:
    """Check if two cropped regions differ meaningfully."""
    diff = cv2.absdiff(a, b)
    mean_diff = np.mean(diff)
    return mean_diff > threshold


def find_overlap(prev_gray: "cv2.Mat", curr_gray: "cv2.Mat") -> int | None:
    """Find how many pixels the log scrolled up between two frames.

    Tries every possible shift from 1 to h-1 and picks the one with the
    highest similarity. Returns the shift in pixels, or None if no clear
    winner is found (e.g. channel switch).
    """
    h, w = prev_gray.shape

    best_shift = None
    best_score = -1.0
    second_score = -1.0

    edge = 5  # ignore shifts within 5px of either edge
    for shift in range(edge, h - edge):
        prev_slice = prev_gray[shift:, :]
        curr_slice = curr_gray[:h - shift, :]

        diff = cv2.absdiff(prev_slice, curr_slice)
        mean_diff = np.mean(diff)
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


def preprocess_for_ocr(crop: "cv2.Mat", scale: int = 3) -> "cv2.Mat":
    """Upscale and binarize the crop for better OCR accuracy."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    upscaled = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    _, binary = cv2.threshold(upscaled, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return binary


def _parse_ocr_data(data: dict, scale: int) -> list[dict]:
    """Parse pytesseract output into lines with confidence and y-position."""
    raw_lines = {}
    for i in range(len(data["text"])):
        word = data["text"][i].strip()
        if not word:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        conf = data["conf"][i]
        if conf < 0:
            conf = 0
        if key not in raw_lines:
            raw_lines[key] = {"words": [], "top": data["top"][i]}
        raw_lines[key]["words"].append((word, float(conf)))
        raw_lines[key]["top"] = min(raw_lines[key]["top"], data["top"][i])

    sorted_keys = sorted(raw_lines.keys())
    lines = []
    for key in sorted_keys:
        entry = raw_lines[key]
        words_confs = entry["words"]
        text = " ".join(w for w, _ in words_confs)
        avg_conf = sum(c for _, c in words_confs) / len(words_confs)
        y_original = entry["top"] / scale
        lines.append({
            "text": text,
            "confidence": round(avg_conf, 1),
            "y": round(y_original, 1),
        })

    # Merge lines that don't start with a game timestamp into the previous line
    timestamp_pattern = re.compile(r"^\d{1,2}:\d{2}\s")
    merged = []
    for line in lines:
        if timestamp_pattern.match(line["text"]):
            merged.append(line)
        elif merged:
            prev = merged[-1]
            prev_words = prev["text"].count(" ") + 1
            cur_words = line["text"].count(" ") + 1
            total = prev_words + cur_words
            prev["confidence"] = round(
                (prev["confidence"] * prev_words + line["confidence"] * cur_words) / total, 1
            )
            prev["text"] += " " + line["text"]
        else:
            merged.append(line)

    return merged


def ocr_job(png_path: str, scale: int) -> list[dict]:
    """OCR a single crop from disk. Runs in a worker process."""
    crop = cv2.imread(png_path)
    if crop is None or crop.shape[0] < 3:
        return []
    processed = preprocess_for_ocr(crop, scale)
    data = pytesseract.image_to_data(
        processed,
        config=f"--psm 6 --tessdata-dir {_TESSDATA_DIR}"
               " -c tessedit_char_whitelist="
               "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ().\\',:%-",
        output_type=pytesseract.Output.DICT,
    )
    return _parse_ocr_data(data, scale)


def format_timestamp(frame_number: int, fps: float) -> str:
    total_seconds = frame_number / fps
    minutes = int(total_seconds // 60)
    seconds = total_seconds % 60
    return f"{minutes:02d}:{seconds:05.2f}"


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
    parser.add_argument("--scale", type=int, default=4,
                        help="Upscale factor for OCR preprocessing (default: 4)")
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
    if crops_dir.exists():
        shutil.rmtree(crops_dir)
    crops_dir.mkdir()

    # Load calibration
    cal = load_calibration(args.calibration)
    log_region = cal["server_log"]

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
    # Each job: (frame_number, shift, timestamp, crop_path)
    job_manifest = []
    prev_crop_gray = None
    frame_number = start_frame

    print("Phase 1: Scanning for changes...")
    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        crop = crop_region(frame, log_region)
        crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        h = crop_gray.shape[0]

        if prev_crop_gray is None or frames_differ(crop_gray, prev_crop_gray, args.diff_threshold):
            shift = None
            if prev_crop_gray is not None:
                shift = find_overlap(prev_crop_gray, crop_gray)

            if shift is not None:
                ocr_crop = crop[h - shift:, :]
            else:
                ocr_crop = crop

            timestamp = format_timestamp(frame_number, fps)
            crop_path = str(crops_dir / f"{frame_number:06d}.png")
            cv2.imwrite(crop_path, ocr_crop)

            job_manifest.append((frame_number, shift, timestamp, crop_path))

            if debug_dir is not None:
                cv2.imwrite(str(debug_dir / f"frame_{frame_number:06d}.png"), crop)

        prev_crop_gray = crop_gray
        frame_number += 1

        if frame_number % 3000 == 0:
            elapsed = time.time() - t_start
            pct = (frame_number - start_frame) / (end_frame - start_frame) * 100
            print(f"  {pct:.0f}% ({frame_number}/{end_frame}) — {len(job_manifest)} changes — {elapsed:.1f}s")

    cap.release()
    scan_elapsed = time.time() - t_start
    print(f"  Scan complete: {len(job_manifest)} changes in {scan_elapsed:.1f}s")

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
            future = pool.submit(ocr_job, crop_path, args.scale)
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
    log_entries = []
    for idx, (frame_num, shift, timestamp, crop_path) in enumerate(job_manifest):
        lines = ocr_results[idx]
        status = "new" if shift is not None else "full"
        for line_num, line in enumerate(lines, start=1):
            log_entries.append({
                "timestamp": timestamp,
                "frame": frame_num,
                "line": line_num,
                "text": line["text"],
                "confidence": line["confidence"],
                "status": status,
            })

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
