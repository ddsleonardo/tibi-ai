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
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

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


def _whole_word(letters: list[ocr_mod.Token], tok: ocr_mod.Token) -> list | None:
    """Return [x_start, x_end, text] of the letters' word(s) that `tok` touches."""
    words: list[list[ocr_mod.Token]] = []
    for t in letters:
        if not t.text.isalnum():
            words.append([])   # punctuation ends a word
        elif words and words[-1] and t.x_start - words[-1][-1].x_end < ocr_mod.MIN_SPACE_GAP:
            words[-1].append(t)
        else:
            words.append([t])
    touched = [t for w in words if w and w[0].x_start < tok.x_end and w[-1].x_end > tok.x_start for t in w]
    if not touched:
        return None
    return [touched[0].x_start, touched[-1].x_end, ocr_mod.join_tokens(touched)[0]]


def _segments(tokens: list[ocr_mod.Token], letters: list[ocr_mod.Token]) -> list[dict]:
    """Say where each piece of a line was read and by which kind of glyph.

    Neighbouring characters are joined into one segment up to the next space;
    its "chars" keep their own [x_start, x_end, text].

    `letters` is the same line read with character glyphs alone. A word glyph
    that reads differently there gets "letters", the other reading: a word glyph
    can win on a word it merely resembles, like "tree" on "true". "whole_word" is
    where the letters put the word around it, as the right place to cut a glyph.
    """
    segments: list[dict] = []
    for tok in tokens:
        last = segments[-1] if segments else None
        if (last and not tok.is_word and last["glyph"] == "char"
                and tok.x_start - last["x_end"] < ocr_mod.MIN_SPACE_GAP):
            last["x_end"] = tok.x_end
            last["text"] += tok.text
            last["chars"].append([tok.x_start, tok.x_end, tok.text])
        else:
            segments.append({"x_start": tok.x_start, "x_end": tok.x_end, "text": tok.text,
                             "glyph": "word" if tok.is_word else "char",
                             "chars": [[tok.x_start, tok.x_end, tok.text]]})
        if tok.is_word:
            under = [t for t in letters if tok.x_start <= (t.x_start + t.x_end) / 2 < tok.x_end]
            other, _ = ocr_mod.join_tokens(under)
            if other.replace(" ", "") != tok.text.replace(" ", ""):
                segments[-1]["letters"] = other
                segments[-1]["whole_word"] = _whole_word(letters, tok)
    return segments


class _Reader:
    """Reads crops of one region with the glyphs as they are right now."""

    def __init__(self, stem: str, region_name: str) -> None:
        video_dir = output_dir_for(stem)
        self.out_dir = video_dir / "_ocr_sample"

        cal_path = video_dir / "_calibration" / "calibration.json"
        if not cal_path.exists():
            raise ValueError(f"calibration not found at {cal_path}")
        self.region = load_calibration(str(cal_path)).get(region_name)
        if not self.region:
            raise ValueError(f"region '{region_name}' not in calibration")
        self.region_name = region_name

        # Static line positions and background plate, same as learn_word_glyphs.
        self.line_ys = find_lines(self.region).line_ys
        self.bg = load_bg_template(video_dir / "_calibration" / f"bg_{region_name}.png")
        if self.bg is None:
            self.bg = load_bg_template(ocr_mod.BG_TEMPLATE)

        # Word glyphs switched off for this video; may not exist on first run.
        blacklist_path = video_dir / "_word_glyphs" / "blacklist.json"
        blacklist = set(json.loads(blacklist_path.read_text())) if blacklist_path.exists() else set()
        self.glyphs = ocr_mod.prepare_glyphs()
        self.all_word_glyphs = ocr_mod.load_word_glyphs()
        self.word_glyphs = [g for g in self.all_word_glyphs if g[0] not in blacklist]
        self.strips: list[np.ndarray] = []

    def binarize(self, crop_bgr: np.ndarray) -> np.ndarray:
        """Turn a crop black and white, the way learn_word_glyphs does."""
        if crop_bgr.shape[:2] != (self.region["h"], self.region["w"]):
            raise ValueError("The video was re-calibrated since this sample. Re-run the step.")
        if self.bg is not None:
            return process_frame(crop_bgr, self.bg)
        return ocr_mod.binarize_white(crop_bgr)

    def read(self, crop_bgr: np.ndarray) -> tuple[list[dict], list[str]]:
        """Return the lines read from a crop, and what looks wrong with them."""
        bw = self.binarize(crop_bgr)
        lines = []
        for line_y in self.line_ys:
            strip = bw[line_y : line_y + ocr_mod.GLYPH_HEIGHT, :]
            self.strips.append(strip)
            tokens = ocr_mod.ocr_line_tokens(strip, self.glyphs, self.word_glyphs)
            letters = ocr_mod.ocr_line_tokens(strip, self.glyphs)
            text, _first_x = ocr_mod.join_tokens(tokens)
            if not text.strip():
                continue
            lines.append({
                "text": text,
                "has_timestamp": bool(_TIMESTAMP_RE.match(text.strip())),
                "is_continuation": ocr_mod.is_continuation_line(strip),
                "y": int(line_y),
                "segments": _segments(tokens, letters),
            })

        if not lines:
            return lines, ["empty"]
        if any(not ln["has_timestamp"] and not ln["is_continuation"] for ln in lines):
            return lines, ["no_timestamp"]
        return lines, []

    def save(self, results: list[dict]) -> None:
        """Write matched_glyphs.json, then results.json, which marks the step done."""
        # Scan the FULL set, so switched-off phrases remain visible for review.
        matched = ocr_mod.scan_word_glyph_matches(self.strips, self.all_word_glyphs)
        (self.out_dir / "matched_glyphs.json").write_text(json.dumps(
            [{"phrase": phrase, "score": round(score, 4)} for phrase, score in matched], indent=2))
        (self.out_dir / "results.json").write_text(json.dumps(results))


def _pick_frames(total: int, fps: float, n: int, random_frames: bool) -> list[int]:
    """Pick n frames, at random or evenly spaced, skipping the first and last 2 s."""
    margin = max(1, int(fps * 2))
    usable = max(1, total - 2 * margin)
    if random_frames:
        return sorted(random.sample(range(margin, margin + usable), min(n, usable)))
    if n == 1:
        return [margin + usable // 2]
    return [margin + int(i * usable / (n - 1)) for i in range(n)]


def sample(video_path: Path, n_frames: int, region_name: str, random_frames: bool = False) -> None:
    try:
        reader = _Reader(video_path.stem, region_name)
    except ValueError as exc:
        print(f"ERROR: {exc}", flush=True)
        sys.exit(1)
    reader.out_dir.mkdir(parents=True, exist_ok=True)
    r = reader.region

    # Open video.
    cap = cv2.VideoCapture(str(video_path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0

    indices = _pick_frames(total, fps, n_frames, random_frames)

    results = []
    for i, frame_no in enumerate(indices):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
        ret, frame = cap.read()
        if not ret:
            print(f"[{i+1}/{n_frames}] frame {frame_no}: could not read", flush=True)
            continue

        crop_bgr = frame[r["y"]:r["y"]+r["h"], r["x"]:r["x"]+r["w"]]
        filename = f"{i:02d}_frame.png"
        cv2.imwrite(str(reader.out_dir / filename), crop_bgr)
        lines, warnings = reader.read(crop_bgr)
        results.append({
            "frame_no": frame_no,
            "video_timestamp": _video_timestamp(frame_no, fps),
            "region": region_name,
            "lines": lines,
            "frame_image": filename,
            "warnings": warnings,
        })
        print(f"[{i+1}/{n_frames}] frame {frame_no} ({_video_timestamp(frame_no, fps)}) "
              f"— {len(lines)} lines — {', '.join(warnings) or 'ok'}", flush=True)

    cap.release()
    reader.save(results)
    print(json.dumps({"OCR_SAMPLE_DONE": True, "count": len(results)}), flush=True)


def _load_results(stem: str) -> list[dict]:
    path = output_dir_for(stem) / "_ocr_sample" / "results.json"
    if not path.exists():
        raise ValueError("There is no OCR sample yet. Run the step first.")
    return json.loads(path.read_text())


def reread(stem: str) -> None:
    """Read the saved frames again, after the word glyphs changed. No video needed.

    Raises ValueError if the saved frames can no longer be read.
    """
    results = _load_results(stem)
    if not results:
        return
    reader = _Reader(stem, results[0].get("region", "server_log"))
    crops = [cv2.imread(str(reader.out_dir / r["frame_image"])) for r in results]
    with ThreadPoolExecutor() as pool:   # someone is waiting for this one
        for r, read in zip(results, pool.map(reader.read, crops), strict=True):
            r["lines"], r["warnings"] = read
    reader.save(results)


def cut_glyph(stem: str, frame_no: int, y: int, x_start: int, x_end: int) -> np.ndarray:
    """Cut a word glyph out of a line of a sampled frame, trimmed to its lit pixels.

    Raises ValueError if there is no text there.
    """
    frame = next((r for r in _load_results(stem) if r["frame_no"] == frame_no), None)
    if frame is None:
        raise ValueError(f"Frame {frame_no} is not in the sample.")
    reader = _Reader(stem, frame.get("region", "server_log"))
    bw = reader.binarize(cv2.imread(str(reader.out_dir / frame["frame_image"])))
    if y not in reader.line_ys:
        raise ValueError(f"No line starts at y={y}.")
    strip = bw[y : y + ocr_mod.GLYPH_HEIGHT]
    lit = np.flatnonzero(strip[:, max(0, x_start) : max(0, x_end)].any(axis=0))
    if not lit.size:
        raise ValueError("There is no text in that selection.")
    x0 = max(0, x_start) + int(lit[0])
    x1 = max(0, x_start) + int(lit[-1]) + 1
    # Glyphs from learn_word_glyphs end in one blank column. Match them.
    return np.pad(strip[:, x0:x1], ((0, 0), (0, 1)))


def main() -> None:
    ap = argparse.ArgumentParser(description="Sample OCR diagnostic")
    ap.add_argument("video", help="Path to video file")
    ap.add_argument("--frames", type=int, default=5, help="Number of frames to sample")
    ap.add_argument("--region", default="server_log", help="Calibrated region to OCR")
    ap.add_argument("--random", action="store_true",
                    help="Read random frames, and skip the scan for new words")
    args = ap.parse_args()

    if not args.random:
        discover(args.video, args.region, non_interactive=True)
    sample(Path(args.video), args.frames, args.region, args.random)


if __name__ == "__main__":
    main()
