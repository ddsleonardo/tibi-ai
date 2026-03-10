"""
OCR the cropped frames produced by scan_frames.py (or extract_log.py Phase 1).

Reads PNGs from the crops directory, runs template-matching OCR on each,
and assembles the final log.json.

Usage:
    python ocr_frames.py <output_dir> [--workers 4]
"""

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import re

from extract_log import ocr_job, _GAME_TS_RE
from ocr_template import prepare_glyphs, load_bg_template


def main():
    parser = argparse.ArgumentParser(description="OCR cropped frames into log.json")
    parser.add_argument("output_dir", help="Output directory containing _crops/ and manifest.json")
    parser.add_argument("--workers", type=int, default=4,
                        help="Number of OCR worker processes (default: 4)")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    manifest_path = output_dir / "manifest.json"
    if not manifest_path.exists():
        print(f"Error: {manifest_path} not found. Run scan_frames.py first.")
        return

    with open(manifest_path) as f:
        job_manifest = json.load(f)

    total_jobs = len(job_manifest)
    print("Loading glyphs...")
    glyphs = prepare_glyphs()
    bg = load_bg_template()
    print(f"OCR on {total_jobs} crops with {args.workers} workers...")
    t_start = time.time()

    ocr_results = [None] * total_jobs
    completed = 0

    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {}
        for idx, job in enumerate(job_manifest):
            future = pool.submit(ocr_job, job["crop_path"], glyphs, bg)
            futures[future] = idx

        for future in as_completed(futures):
            idx = futures[future]
            ocr_results[idx] = future.result()
            completed += 1
            if completed % 50 == 0 or completed == total_jobs:
                elapsed = time.time() - t_start
                rate = completed / elapsed if elapsed > 0 else 0
                eta = (total_jobs - completed) / rate if rate > 0 else 0
                print(f"  {completed}/{total_jobs} ({completed * 100 // total_jobs}%) — {elapsed:.0f}s elapsed — ~{eta:.0f}s remaining")

    elapsed = time.time() - t_start
    print(f"  OCR complete in {elapsed:.1f}s")

    # Assemble log entries, stitching wrapped continuation lines
    log_entries = []
    for idx, job in enumerate(job_manifest):
        lines = ocr_results[idx]
        found_ts = False
        for line_num, text in enumerate(lines, start=1):
            text = text.strip()
            if not text:
                continue
            if not _GAME_TS_RE.match(text):
                if found_ts and log_entries:
                    log_entries[-1]["text"] += " " + text
                continue
            found_ts = True
            log_entries.append({
                "timestamp": job["timestamp"],
                "frame": job["frame"],
                "line": line_num,
                "text": text,
                "status": job["status"],
            })

    output_path = output_dir / "log.json"
    with open(output_path, "w") as f:
        json.dump(log_entries, f, indent=2)

    print(f"\n{len(log_entries)} log entries from {total_jobs} OCR calls.")
    print(f"Output saved to {output_path}")


if __name__ == "__main__":
    main()
