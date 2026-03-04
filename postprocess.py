"""
Post-process extracted log: classify messages with templates.

Usage:
    python postprocess.py <video_path> [--output-dir output/<video>/]
"""

import argparse
import json
import time
from multiprocessing import Pool, cpu_count
from pathlib import Path

from templates import match_line


def _classify_entry(item: dict) -> dict:
    """Classify a single entry. Returns dict with 'matched' key."""
    result = match_line(item["text"])
    base = {
        "timestamp": item["timestamp"],
        "frame": item["frame"],
        "line": item.get("line", 0),
        "confidence": item.get("confidence", 0),
        "status": item.get("status", "new"),
    }
    if result is None:
        return {"matched": False, **base, "text": item["text"]}
    return {"matched": True, **base, **result}


def main():
    parser = argparse.ArgumentParser(description="Post-process log: classify messages")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None,
                        help="Output directory (default: output/<video_name>/)")
    args = parser.parse_args()

    t0 = time.time()

    # Derive output directory from video filename
    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else Path("output") / video_name
    output_dir.mkdir(parents=True, exist_ok=True)

    input_path = output_dir / "log.json"
    with open(input_path) as f:
        entries = json.load(f)

    total = len(entries)
    print(f"Classifying {total} entries across {cpu_count()} cores...")

    # Parallel classification
    with Pool() as pool:
        results = []
        for i, result in enumerate(pool.imap(_classify_entry, entries, chunksize=100)):
            results.append(result)
            if (i + 1) % 500 == 0 or i + 1 == total:
                pct = (i + 1) / total * 100
                elapsed = time.time() - t0
                print(f"  {i + 1}/{total} ({pct:.0f}%) - {elapsed:.1f}s", end="\r")

    print()

    # Split results
    clean_entries = []
    rejected_entries = []
    type_counts = {}

    for r in results:
        if r.pop("matched"):
            clean_entries.append(r)
            t = r["type"]
            type_counts[t] = type_counts.get(t, 0) + 1
        else:
            rejected_entries.append(r)

    # Save outputs
    output_path = output_dir / "clean_log.json"
    with open(output_path, "w") as f:
        json.dump(clean_entries, f, indent=2)

    rejected_path = output_dir / "rejected_log.json"
    with open(rejected_path, "w") as f:
        json.dump(rejected_entries, f, indent=2)

    # Summary
    elapsed = time.time() - t0
    print(f"Original: {total} entries")
    print(f"Matched: {len(clean_entries)} | Rejected: {len(rejected_entries)}")
    print()
    print("By type:")
    for t, c in sorted(type_counts.items(), key=lambda x: -x[1]):
        print(f"  {t}: {c}")
    print()
    print(f"Clean log saved to {output_path}")
    print(f"Rejected log saved to {rejected_path} ({len(rejected_entries)} entries)")
    print(f"Done in {elapsed:.1f}s")


if __name__ == "__main__":
    main()
