"""
extract_equipment.py — Read what the player wore, halfway through a video.

Usage:
    tibiai equipment "videos/<video>.mp4"
    tibiai equipment "videos/<video>.mp4" --at 600

The first run downloads the pictures of every wearable item from
static.tibia.com (~1,800 small files, under a minute) and caches them.

Output: output/<video>/equipment.json
"""

from __future__ import annotations

import argparse
import json

import cv2

from tibiai.core import equipment
from tibiai.paths import output_dir

# Animated items (rings, amulets) look like their picture only now and then.
SAMPLES     = 9
SAMPLE_GAP  = 0.37   # seconds; not a divisor of the animations' 0.1 s steps


def sample_frames(video: str, at: float | None) -> tuple[list, float]:
    """Return SAMPLES frames from ``at`` (default: halfway) and that second."""
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    first = int(at * fps) if at is not None else int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) // 2
    cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    wanted, frames = {int(k * SAMPLE_GAP * fps) for k in range(SAMPLES)}, []
    for i in range(max(wanted) + 1):
        if not cap.grab():
            break
        if i in wanted:
            frames.append(cap.retrieve()[1])
    cap.release()
    return frames, first / fps


def main() -> None:
    parser = argparse.ArgumentParser(description="Read worn equipment and imbuements from a video")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--at", type=float, default=None, help="Second to look at (default: halfway)")
    args = parser.parse_args()

    frames, at = sample_frames(args.video, args.at)
    if not frames:
        raise SystemExit(f"Could not read {args.video}")

    result = {"read_at_s": round(at, 2), "found": False, "slots": {}}
    heart = equipment.find_inventory(frames[0])
    if heart is None:
        print("No inventory on screen (or the recording was rescaled).")
    else:
        slots = equipment.read_slots(frames, heart, equipment.load_library())
        imbued = equipment.read_imbuements(frames[0], heart)
        for slot, imbuements in (imbued or {}).items():
            if slot in slots:
                slots[slot]["imbuements"] = imbuements
        result.update(found=True, slots=slots)
        for slot, s in slots.items():
            names = ", ".join(i["name"] or "unknown" for i in s.get("imbuements", []))
            print(f"  {slot:9} {s['item'] or 'unknown'}" + (f"  [{names}]" if names else ""))
        if imbued is None:
            print("  The Imbuements tracker is not open.")

    out = output_dir(args.video) / "equipment.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
