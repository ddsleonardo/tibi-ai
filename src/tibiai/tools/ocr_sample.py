"""
ocr_sample.py — Try the OCR on a video before the full run.

Scans the video for words the OCR has no glyph for yet and stages them for
review (see learn_word_glyphs.py), then reads N evenly-spaced frames and reports
any suspicious results.

Output (written under output/<stem>/_ocr_sample/):
    <n>_frame.png     — raw region crop for each sampled frame
    results.json      — list of {frame_no, video_timestamp, lines, warnings};
                        written last, so it marks the step as done

Prints a JSON sentinel on the last line when done:
    {"OCR_SAMPLE_DONE": true, "count": N}

Usage:
    tibiai ocr-sample videos/my_run.mp4
    tibiai ocr-sample videos/my_run.mp4 --frames 10 --region server_log
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import cv2

from tibiai.core import ocr as ocr_mod
from tibiai.paths import output_dir as output_dir_for
from tibiai.pipeline.frame_harvesting import (
    find_lines,
    load_bg_template,
    load_calibration,
    process_frame,
)
from tibiai.tools.learn_word_glyphs import discover

_TIMESTAMP_RE = re.compile(r'^\d{1,2}:\d{2}')


def _video_timestamp(frame_no: int, fps: float) -> str:
    total = frame_no / fps
    m = int(total // 60)
    s = total % 60
    return f"{m:02d}:{s:05.2f}"


def _segments(tokens: list[ocr_mod.Token]) -> list[dict]:
    """Say where each piece of a line was read and by which kind of glyph.

    Neighbouring characters are joined into one segment up to the next space.
    """
    segments: list[dict] = []
    for tok in tokens:
        last = segments[-1] if segments else None
        if (last and not tok.is_word and last["glyph"] == "char"
                and tok.x_start - last["x_end"] < ocr_mod.MIN_SPACE_GAP):
            last["x_end"] = tok.x_end
            last["text"] += tok.text
        else:
            segments.append({"x_start": tok.x_start, "x_end": tok.x_end, "text": tok.text,
                             "glyph": "word" if tok.is_word else "char"})
    return segments


def sample(video_path: Path, n_frames: int, region_name: str) -> None:
    stem = video_path.stem
    out_dir = output_dir_for(stem) / "_ocr_sample"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Load per-video calibration.
    cal_path = output_dir_for(stem) / "_calibration" / "calibration.json"
    if not cal_path.exists():
        print(f"ERROR: calibration not found at {cal_path}", flush=True)
        sys.exit(1)
    cal = load_calibration(str(cal_path))
    region = cal.get(region_name)
    if not region:
        print(f"ERROR: region '{region_name}' not in calibration", flush=True)
        sys.exit(1)

    rx, ry, rw, rh = region["x"], region["y"], region["w"], region["h"]

    # Load per-video glyph blacklist (may not exist on first run).
    blacklist_path = output_dir_for(stem) / "_word_glyphs" / "blacklist.json"
    blacklist: set[str] = set()
    if blacklist_path.exists():
        with open(blacklist_path) as f:
            blacklist = set(json.load(f))

    # Load OCR assets.
    glyphs          = ocr_mod.prepare_glyphs()
    word_glyphs     = ocr_mod.load_word_glyphs(blacklist=blacklist)  # filtered — used for OCR
    all_word_glyphs = ocr_mod.load_word_glyphs()                     # unfiltered — used for discovery scan

    # Load per-video background template (same path as learn_word_glyphs uses).
    bg_path = output_dir_for(stem) / "_calibration" / f"bg_{region_name}.png"
    bg = load_bg_template(bg_path)
    if bg is None:
        bg = load_bg_template(ocr_mod.BG_TEMPLATE)

    # Get static line positions from calibration (same as learn_word_glyphs).
    linemap = find_lines(region)

    # Open video.
    cap = cv2.VideoCapture(str(video_path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0

    # Evenly distribute sample points across the video (skip first/last 2 s).
    margin = max(1, int(fps * 2))
    usable = max(1, total - 2 * margin)
    if n_frames == 1:
        indices = [margin + usable // 2]
    else:
        indices = [margin + int(i * usable / (n_frames - 1)) for i in range(n_frames)]

    all_line_strips: list = []
    results = []
    for i, frame_no in enumerate(indices):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
        ret, frame = cap.read()
        if not ret:
            print(f"[{i+1}/{n_frames}] frame {frame_no}: could not read", flush=True)
            continue

        crop_bgr = frame[ry:ry+rh, rx:rx+rw]
        filename = f"{i:02d}_frame.png"
        cv2.imwrite(str(out_dir / filename), crop_bgr)

        # Use the same binarization pipeline as learn_word_glyphs.py:
        # process_frame = bg-subtract + grayscale + threshold 128.
        if bg is not None:
            bw = process_frame(crop_bgr, bg)
        else:
            bw = ocr_mod.binarize_white(crop_bgr)

        line_data = []
        for line_y in linemap.line_ys:
            line_strip = bw[line_y : line_y + ocr_mod.GLYPH_HEIGHT, :]
            all_line_strips.append(line_strip)
            tokens = ocr_mod.ocr_line_tokens(line_strip, glyphs, word_glyphs)
            text, _first_x = ocr_mod.join_tokens(tokens)
            if not text.strip():
                continue
            is_cont = ocr_mod.is_continuation_line(line_strip)
            has_ts = bool(_TIMESTAMP_RE.match(text.strip()))
            line_data.append({
                "text": text,
                "has_timestamp": has_ts,
                "is_continuation": is_cont,
                "y":               int(line_y),
                "segments":        _segments(tokens),
            })

        warnings: list[str] = []
        if not line_data:
            warnings.append("empty")
        elif any(not ld["has_timestamp"] and not ld["is_continuation"] for ld in line_data):
            warnings.append("no_timestamp")

        results.append({
            "frame_no": frame_no,
            "video_timestamp": _video_timestamp(frame_no, fps),
            "lines": line_data,
            "frame_image": filename,
            "warnings": warnings,
        })

        status = "ok" if not warnings else ", ".join(warnings)
        print(f"[{i+1}/{n_frames}] frame {frame_no} ({_video_timestamp(frame_no, fps)}) "
              f"— {len(line_data)} lines — {status}", flush=True)

    cap.release()

    # Discovery scan: find all word glyphs that match at >= WORD_DISCOVERY_THRESHOLD.
    # Uses the FULL unfiltered set so blacklisted phrases remain visible for review.
    print("Scanning word glyphs at discovery threshold...", flush=True)
    matched = ocr_mod.scan_word_glyph_matches(all_line_strips, all_word_glyphs)
    matched_data = [{"phrase": phrase, "score": round(score, 4)} for phrase, score in matched]
    with open(out_dir / "matched_glyphs.json", "w") as f:
        json.dump(matched_data, f, indent=2)
    print(f"  {len(matched_data)} word glyph(s) matched at "
          f">= {ocr_mod.WORD_DISCOVERY_THRESHOLD}", flush=True)

    with open(out_dir / "results.json", "w") as f:
        json.dump(results, f, indent=2)

    print(json.dumps({"OCR_SAMPLE_DONE": True, "count": len(results)}), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Sample OCR diagnostic")
    ap.add_argument("video", help="Path to video file")
    ap.add_argument("--frames", type=int, default=5, help="Number of frames to sample")
    ap.add_argument("--region", default="server_log", help="Calibrated region to OCR")
    args = ap.parse_args()

    discover(args.video, args.region, non_interactive=True)
    sample(Path(args.video), args.frames, args.region)


if __name__ == "__main__":
    main()
