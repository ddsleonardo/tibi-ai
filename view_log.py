"""
View extracted log grouped by frame number.

Usage:
    python view_log.py [--input log.json]
"""

import argparse
import json
from itertools import groupby


def main():
    parser = argparse.ArgumentParser(description="View log grouped by frame")
    parser.add_argument("--input", default="log.json", help="Log file to view")
    args = parser.parse_args()

    with open(args.input) as f:
        entries = json.load(f)

    for frame, group in groupby(entries, key=lambda e: e["frame"]):
        items = list(group)
        ts = items[0]["timestamp"]
        print(f"--- Frame {frame} ({ts}) ---")
        for item in items:
            print(f"  {item['text']}")
        print()


if __name__ == "__main__":
    main()
