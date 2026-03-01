"""
Post-process extracted log: classify with templates and save server log
region snapshots.

Usage:
    python postprocess.py <video_path> [--input log.json] [--output clean_log.json] [--snapshots snapshots/]
"""

import argparse
import json
import sys
from itertools import groupby
from pathlib import Path

import cv2

from templates import match_line


def load_calibration(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def crop_region(frame: "cv2.Mat", region: dict) -> "cv2.Mat":
    r = region
    return frame[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]


def main():
    parser = argparse.ArgumentParser(description="Post-process log: classify, save snapshots")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default: output/<video_name>/)")
    parser.add_argument("--calibration", default="calibration.json", help="Calibration file")
    args = parser.parse_args()

    # Derive output directory from video filename
    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    output_dir.mkdir(parents=True, exist_ok=True)

    input_path = output_dir / "log.json"
    with open(input_path) as f:
        entries = json.load(f)

    cal = load_calibration(args.calibration)
    log_region = cal["server_log"]

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        print(f"Error: cannot open video '{args.video}'")
        sys.exit(1)

    snapshot_dir = output_dir / "snapshots"
    snapshot_dir.mkdir(exist_ok=True)

    # Classify entries
    clean_entries = []
    matched_count = 0
    discarded_count = 0
    type_counts = {}

    for frame_num, group in groupby(entries, key=lambda e: e["frame"]):
        items = list(group)
        frame_entries = []

        for item in items:
            result = match_line(item["text"])
            if result is None:
                discarded_count += 1
                continue

            matched_count += 1
            t = result["type"]
            type_counts[t] = type_counts.get(t, 0) + 1

            entry = {
                "timestamp": item["timestamp"],
                "frame": item["frame"],
                "line": item.get("line", 0),
                "confidence": item.get("confidence", 0),
                "status": item.get("status", "new"),
                **result,
            }

            frame_entries.append(entry)

        if frame_entries:
            # Save snapshot for this frame
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_num)
            ret, frame = cap.read()
            if ret:
                crop = crop_region(frame, log_region)
                snapshot_path = snapshot_dir / f"frame_{frame_num:06d}.png"
                cv2.imwrite(str(snapshot_path), crop)
                for entry in frame_entries:
                    entry["snapshot"] = str(snapshot_path)

            clean_entries.extend(frame_entries)

    cap.release()

    # Save clean log
    output_path = output_dir / "clean_log.json"
    with open(output_path, "w") as f:
        json.dump(clean_entries, f, indent=2)

    # Summary
    print(f"Original: {len(entries)} entries")
    print(f"Matched: {matched_count} | Discarded: {discarded_count}")
    print()
    print("By type:")
    for t, c in sorted(type_counts.items(), key=lambda x: -x[1]):
        print(f"  {t}: {c}")
    print()
    print(f"Snapshots saved to {snapshot_dir}/")
    print(f"Clean log saved to {output_path}")
    print()

    # Print entries grouped by frame
    for frame_num, group in groupby(clean_entries, key=lambda e: e["frame"]):
        items = list(group)
        ts = items[0]["timestamp"]
        print(f"--- Frame {frame_num} ({ts}) ---")
        for item in items:
            print(f"  L{item['line']} {item['status']} [{item['type']}] {item['corrected']} ({item['confidence']:.0f}%)")
        print()


if __name__ == "__main__":
    main()
