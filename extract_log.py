"""
Server Log extraction pipeline.
Reads a video, detects changes in the Server Log region, OCRs the full
region, and uses overlap detection to label lines as "old" or "new".

Usage:
    python extract_log.py <video_path> [--calibration calibration.json] [--output log.json]
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytesseract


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


def ocr_region(crop: "cv2.Mat", scale: int = 3) -> list[dict]:
    """OCR the full log region and return lines with confidence and y-position.

    Returns a list of dicts with keys: text, confidence (0-100), y (top pixel
    in original image coordinates).
    """
    if crop.shape[0] < 3:
        return []
    processed = preprocess_for_ocr(crop, scale)
    data = pytesseract.image_to_data(processed, output_type=pytesseract.Output.DICT)

    # Group words by Tesseract's line number (block_num, par_num, line_num)
    # Track the y-position (top) of each line from the first word
    raw_lines = {}  # key -> {"words": [(word, conf)], "top": int}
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
        # Use the minimum top value for this line
        raw_lines[key]["top"] = min(raw_lines[key]["top"], data["top"][i])

    # Build lines sorted by position
    sorted_keys = sorted(raw_lines.keys())
    lines = []
    for key in sorted_keys:
        entry = raw_lines[key]
        words_confs = entry["words"]
        text = " ".join(w for w, _ in words_confs)
        avg_conf = sum(c for _, c in words_confs) / len(words_confs)
        # Convert y from upscaled coordinates back to original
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
            # Keep the y of the first (topmost) part
        else:
            merged.append(line)

    return merged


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
    parser.add_argument("--scale", type=int, default=3,
                        help="Upscale factor for OCR preprocessing (default: 3)")
    args = parser.parse_args()

    # Derive output directory from video filename
    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    if args.clean and output_dir.exists():
        import shutil
        shutil.rmtree(output_dir)
        print(f"Cleaned {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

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

    # Process frames
    t_start = time.time()
    log_entries = []
    prev_crop_gray = None
    ocr_count = 0
    frame_number = start_frame
    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        crop = crop_region(frame, log_region)
        crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        h = crop_gray.shape[0]

        if prev_crop_gray is None or frames_differ(crop_gray, prev_crop_gray, args.diff_threshold):
            # Find overlap with previous frame
            shift = None
            if prev_crop_gray is not None:
                shift = find_overlap(prev_crop_gray, crop_gray)

            # Only OCR the new region (bottom `shift` pixels), or full region if no overlap
            if shift is not None:
                ocr_crop = crop[h - shift:, :]
            else:
                ocr_crop = crop

            ocr_count += 1
            lines = ocr_region(ocr_crop, args.scale)
            timestamp = format_timestamp(frame_number, fps)

            for line_num, line in enumerate(lines, start=1):
                status = "new" if shift is not None else "full"

                entry = {
                    "timestamp": timestamp,
                    "frame": frame_number,
                    "line": line_num,
                    "text": line["text"],
                    "confidence": line["confidence"],
                    "status": status,
                }
                log_entries.append(entry)
                print(f"  [{timestamp}] (L{line_num} {status} {line['confidence']:.0f}%) {line['text']}")

            if shift is not None:
                print(f"    ^ scroll={shift}px, new_region={shift}px")

            if debug_dir is not None:
                cv2.imwrite(str(debug_dir / f"frame_{frame_number:06d}.png"), crop)

        prev_crop_gray = crop_gray
        frame_number += 1

        # Progress
        if frame_number % 600 == 0:
            elapsed = time.time() - t_start
            pct = (frame_number - start_frame) / (end_frame - start_frame) * 100
            print(f"  Progress: {pct:.0f}% ({frame_number}/{end_frame}) — {ocr_count} OCR calls — {elapsed:.1f}s elapsed")

    cap.release()
    elapsed = time.time() - t_start

    # Save output
    output_path = output_dir / "log.json"
    with open(output_path, "w") as f:
        json.dump(log_entries, f, indent=2)

    print(f"\nDone in {elapsed:.1f}s. {len(log_entries)} log entries extracted with {ocr_count} OCR calls.")
    print(f"Output saved to {output_path}")


if __name__ == "__main__":
    main()
