"""
extract_proficiency.py — Detect the Weapon Proficiency window in a video and
read the weapon + selected perks it shows.

Players often open the Weapon Proficiency window at the start of a hunt to show
their setup. They may open it more than once (e.g. first on the wrong weapon);
we capture every such event and treat the LAST one as canonical by default.

Usage:
    python extract_proficiency.py "videos/<video>.mp4"
    python extract_proficiency.py "videos/<video>.mp4" --start 0 --end 60
    python extract_proficiency.py "videos/<video>.mp4" --debug

    # Regenerate the detection skeleton + preview field crops from an example
    # frame where the window is open (a lightweight "calibration"):
    python extract_proficiency.py "videos/<video>.mp4" --extract-skeleton --at 9

Output: output/<video>/proficiency.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2

from tibiai.core.proficiency import (
    SKELETON_PATH,
    detect_window,
    load_layout,
    load_ocr_assets,
    load_skeleton,
    read_proficiency,
)
from tibiai.paths import output_dir as output_dir_for

# Samples within this many seconds of each other belong to the same event
# (the window stays open for several seconds once opened).
EVENT_GAP_SECONDS = 2.0


def _sample_detections(video, skeleton, threshold, start, end, step):
    """Yield (timestamp, score, x, y) for sampled frames where the window is
    detected, scanning [start, end] every `step` seconds."""
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    end_frame = min(int(end * fps), total) if end else total
    frame_step = max(1, int(step * fps))

    detections = []
    fn = int(start * fps)
    while fn < end_frame:
        cap.set(cv2.CAP_PROP_POS_FRAMES, fn)
        ret, frame = cap.read()
        if not ret:
            break
        hit = detect_window(frame, skeleton, threshold)
        if hit is not None:
            score, x, y = hit
            detections.append((fn / fps, score, x, y))
        fn += frame_step
    cap.release()
    return detections


def _group_events(detections):
    """Group time-ordered detections into events separated by gaps."""
    events = []
    for det in detections:
        if events and det[0] - events[-1][-1][0] <= EVENT_GAP_SECONDS:
            events[-1].append(det)
        else:
            events.append([det])
    return events


def _read_event(video, event, layout, glyphs, words, debug_dir=None):
    """Read the peak-score frame of one event → dict with reading + metadata."""
    peak = max(event, key=lambda d: d[1])
    t, score, x, y = peak

    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ret, frame = cap.read()
    cap.release()
    if not ret:
        return None

    reading = read_proficiency(frame, (x, y), layout, glyphs, words)

    if debug_dir is not None:
        debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(debug_dir / f"prof_{t:06.1f}s.png"), frame)

    return {
        "start_s": round(event[0][0], 2),
        "end_s": round(event[-1][0], 2),
        "read_at_s": round(t, 2),
        "peak_score": round(score, 4),
        "loc": [x, y],
        "weapon": reading["weapon"],
        "perks": reading["perks"],
    }


def extract_skeleton(video, at_seconds, layout):
    """Re-crop the detection skeleton from `video` at `at_seconds` and save a
    preview of every field box so geometry can be eyeballed. The window must be
    open at that timestamp, positioned as in the reference frame."""
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_MSEC, at_seconds * 1000)
    ret, frame = cap.read()
    cap.release()
    if not ret:
        raise RuntimeError(f"Could not read frame at {at_seconds}s")

    sx, sy = layout["skeleton_ref"]
    sw, sh = layout["skeleton_size"]
    sk = frame[sy : sy + sh, sx : sx + sw]
    SKELETON_PATH.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(SKELETON_PATH), sk)
    print(f"Saved skeleton → {SKELETON_PATH}  ({sw}x{sh} @ {sx},{sy})")

    # Preview: draw every field box on the frame for visual confirmation.
    preview = frame.copy()
    x, y, w, h = layout["weapon_name"]
    cv2.rectangle(preview, (x, y), (x + w, y + h), (0, 255, 255), 1)
    cv2.rectangle(preview, (sx, sy), (sx + sw, sy + sh), (255, 0, 0), 1)
    p = layout["perks"]
    for left in p["cell_left"]:
        bx = left - p["cell_pad_left"]
        cv2.rectangle(preview, (bx, p["y"]), (bx + p["cell_w"], p["y"] + p["h"]), (0, 255, 0), 1)
    out = SKELETON_PATH.parent / "layout_preview.png"
    cv2.imwrite(str(out), preview)
    print(f"Saved field-box preview → {out}")


def main():
    parser = argparse.ArgumentParser(description="Extract Weapon Proficiency window from a video")
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument("--output-dir", default=None, help="Default: output/<video>/")
    parser.add_argument("--start", type=float, default=0, help="Scan start (seconds, default 0)")
    parser.add_argument("--end", type=float, default=60, help="Scan end (seconds, default 60)")
    parser.add_argument("--step", type=float, default=0.5, help="Sample interval (seconds, default 0.5)")
    parser.add_argument("--threshold", type=float, default=None,
                        help="Match threshold (default: layout.json match_threshold)")
    parser.add_argument("--debug", action="store_true", help="Save the read frame of each event")
    parser.add_argument("--extract-skeleton", action="store_true",
                        help="Regenerate skeleton.png + layout preview from --at, then exit")
    parser.add_argument("--at", type=float, default=None,
                        help="Timestamp (seconds) for --extract-skeleton")
    args = parser.parse_args()

    layout = load_layout()

    if args.extract_skeleton:
        if args.at is None:
            parser.error("--extract-skeleton requires --at SECONDS")
        extract_skeleton(args.video, args.at, layout)
        return

    threshold = args.threshold if args.threshold is not None else layout.get("match_threshold", 0.85)
    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else output_dir_for(video_name)
    output_dir.mkdir(parents=True, exist_ok=True)
    debug_dir = (output_dir / "_debug_proficiency") if args.debug else None

    skeleton = load_skeleton()
    glyphs, words = load_ocr_assets()

    print(f"Scanning {args.start:.0f}s–{args.end:.0f}s every {args.step}s (threshold {threshold}) ...")
    detections = _sample_detections(args.video, skeleton, threshold, args.start, args.end, args.step)
    events = _group_events(detections)
    print(f"  {len(detections)} detections → {len(events)} event(s)")

    readings = []
    for ev in events:
        r = _read_event(args.video, ev, layout, glyphs, words, debug_dir)
        if r is not None:
            readings.append(r)
            print(f"  {r['start_s']:.1f}s–{r['end_s']:.1f}s  weapon={r['weapon']!r}  "
                  f"{len(r['perks'])} perk(s)  (score {r['peak_score']})")

    selected_index = len(readings) - 1 if readings else None
    result = {
        "video": video_name,
        "scanned": {"start": args.start, "end": args.end, "step": args.step, "threshold": threshold},
        "events": readings,
        "selected_index": selected_index,
        "selected": readings[selected_index] if selected_index is not None else None,
    }

    out_path = output_dir / "proficiency.json"
    out_path.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {out_path}")
    if result["selected"]:
        sel = result["selected"]
        print(f"Selected (last event): {sel['weapon']}")
        for perk in sel["perks"]:
            print(f"  - [{perk['column']}] {perk['text']}")
    else:
        print("No proficiency window found in the scanned range.")


if __name__ == "__main__":
    main()
