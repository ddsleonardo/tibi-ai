"""
Scan a gameplay video for Server Log changes and save crops to disk.

Phase 1 of the extraction pipeline. Produces:
  - _crops/ directory with PNG files for each changed frame
  - manifest.json with metadata for each crop

Usage:
    python scan_frames.py <video_path> [--calibration calibration.json]
"""

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import cv2
import numpy as np


def load_calibration(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def crop_region(frame, region: dict):
    r = region
    return frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]


def frames_differ(a, b, threshold: float = 5.0) -> bool:
    diff = cv2.absdiff(a, b)
    return np.mean(diff) > threshold


def find_overlap(prev_gray, curr_gray) -> int | None:
    """Find how many pixels the log scrolled up between two frames."""
    h, w = prev_gray.shape

    best_shift = None
    best_score = -1.0
    second_score = -1.0

    edge = 5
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

    gap = best_score - second_score
    if gap < 1.0:
        return None

    return best_shift


def format_timestamp(frame_number: int, fps: float) -> str:
    total_seconds = frame_number / fps
    minutes = int(total_seconds // 60)
    seconds = total_seconds % 60
    return f"{minutes:02d}:{seconds:05.2f}"


def main():
    parser = argparse.ArgumentParser(description="Scan video for Server Log changes")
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
                        help="Save full frame crops (not just new region) for debugging")
    parser.add_argument("--diff-threshold", type=float, default=5.0,
                        help="Mean pixel difference threshold (default: 5.0)")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    if args.clean and output_dir.exists():
        shutil.rmtree(output_dir)
        print(f"Cleaned {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    crops_dir = output_dir / "_crops"
    if crops_dir.exists():
        shutil.rmtree(crops_dir)
    crops_dir.mkdir()

    cal = load_calibration(args.calibration)
    log_region = cal["server_log"]

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        print(f"Error: cannot open video '{args.video}'")
        sys.exit(1)

    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    print(f"Video: {total_frames} frames at {fps:.1f} fps ({total_frames / fps:.1f}s)")

    start_frame = int(args.start * fps)
    end_frame = int(args.end * fps) if args.end is not None else total_frames

    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
    print(f"Processing frames {start_frame} to {end_frame} ({args.start:.0f}s to {(end_frame / fps):.0f}s)")

    debug_dir = None
    if args.debug:
        debug_dir = output_dir / "debug_frames"
        debug_dir.mkdir(exist_ok=True)

    t_start = time.time()
    manifest = []
    prev_crop_gray = None
    frame_number = start_frame

    print("Scanning for changes...")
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

            manifest.append({
                "frame": frame_number,
                "shift": shift,
                "timestamp": timestamp,
                "status": "new" if shift is not None else "full",
                "crop_path": crop_path,
            })

            if debug_dir is not None:
                cv2.imwrite(str(debug_dir / f"frame_{frame_number:06d}.png"), crop)

        prev_crop_gray = crop_gray
        frame_number += 1

        if frame_number % 3000 == 0:
            elapsed = time.time() - t_start
            pct = (frame_number - start_frame) / (end_frame - start_frame) * 100
            print(f"  {pct:.0f}% ({frame_number}/{end_frame}) — {len(manifest)} changes — {elapsed:.1f}s")

    cap.release()
    elapsed = time.time() - t_start

    manifest_path = output_dir / "manifest.json"
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"\nDone in {elapsed:.1f}s. {len(manifest)} changed frames saved to {crops_dir}/")
    print(f"Manifest saved to {manifest_path}")
    print(f"\nNext step: python ocr_frames.py {output_dir}")


if __name__ == "__main__":
    main()
