"""
Frame harvesting — Stage 1 of the pipeline.

Scans a gameplay video for changes in each calibrated chat region and saves
one full-region crop per detected change to disk. No OCR, no overlap detection.

Output (per video):
    output/<video>/
        _frames_server_log/   000123.png ...  __manifest.json
        _frames_local_chat/   000456.png ...  __manifest.json
        _debug_harvest/       linemap_*.png

The manifests produced here are the input to the next pipeline stage (OCR).

Usage:
    python frame_harvesting.py videos/<video>.mp4
    python frame_harvesting.py videos/<video>.mp4 --start 60 --end 300 --clean
"""

import argparse
import json
import logging
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from tibiai.paths import GLOBAL_CALIBRATION
from tibiai.paths import output_dir as output_dir_for

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Font geometry (Tibia's fixed-width bitmap font)
GAME_LINE_STRIDE: int = 13   # 11px glyph + 2px gap
GLYPH_HEIGHT:     int = 11

# Background subtraction: max per-channel distance to count as background
BG_DIFF_THRESHOLD: int = 30

# Binarization: pixels above this → 255 (on), below → 0 (off)
BINARIZE_THRESHOLD: int = 128

# Cheap pre-filter: count raw-gray pixels at 1/4 scale that moved by more than
# CHEAP_PIXEL_DELTA; fewer than CHEAP_MIN_PIXELS of them → skip process_frame.
# Text appearing flips pixels by 100+ grey levels, so a single new line scores
# ~100 regardless of region size or how full the region is; H.264 noise on a
# static frame scores 0. A mean-over-the-region test cannot separate the two:
# its score scales with how much of the region is already occupied, so new lines
# in a mostly-empty region fall under any threshold that survives a busy one.
CHEAP_PIXEL_DELTA: int = 24
CHEAP_MIN_PIXELS: int = 20
CHEAP_SCALE: int = 4  # downscale factor for the cheap pre-filter

# Diff: bottom-line score at or above this → frame has changed
# Tuned via interactive investigation — see investigations/dev_log.md
DIFF_THRESHOLD: float = 0.10

# avg lit pixels per mod-13 phase below this → treat as a gap row
NEAR_ZERO_THRESH: float = 1.0

# Progress bar update interval (frames)
PROGRESS_INTERVAL: int = 100

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Utilities (inlined from extract_log / ocr_template — no project imports)
# ---------------------------------------------------------------------------

def load_calibration(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def format_timestamp(frame_number: int, fps: float) -> str:
    total_seconds = frame_number / fps
    minutes = int(total_seconds // 60)
    seconds = total_seconds % 60
    return f"{minutes:02d}:{seconds:05.2f}"


def remove_background(frame: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """Zero out pixels that match the background template."""
    h = min(frame.shape[0], bg.shape[0])
    w = min(frame.shape[1], bg.shape[1])
    diff = np.abs(frame[:h, :w].astype(np.int16) - bg[:h, :w].astype(np.int16))
    mask = np.max(diff, axis=2) <= BG_DIFF_THRESHOLD
    cleaned = frame.copy()
    cleaned[:h, :w][mask] = 0
    return cleaned


def load_bg_template(path: Path) -> np.ndarray | None:
    if path.exists():
        return cv2.imread(str(path))
    return None


# ---------------------------------------------------------------------------
# Data structure
# ---------------------------------------------------------------------------

@dataclass
class LineMap:
    """Fixed-position text-line layout for a calibrated region."""
    line_ys: list[int]       # y of the first (top) pixel of each text line
    line_start_phase: int    # y % GAME_LINE_STRIDE where lines begin
    crop_height: int
    crop_width: int

    @property
    def n_lines(self) -> int:
        return len(self.line_ys)

    def bottom_line_idx(self) -> int:
        return len(self.line_ys) - 1

    def to_dict(self) -> dict:
        return {
            "line_ys":          self.line_ys,
            "line_start_phase": self.line_start_phase,
            "crop_height":      self.crop_height,
            "crop_width":       self.crop_width,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "LineMap":
        return cls(
            line_ys=d["line_ys"],
            line_start_phase=d["line_start_phase"],
            crop_height=d["crop_height"],
            crop_width=d["crop_width"],
        )


# ---------------------------------------------------------------------------
# Step 1: Frame processing
# ---------------------------------------------------------------------------

def process_frame(crop_bgr: np.ndarray, bg_bgr: np.ndarray) -> np.ndarray:
    """Convert a BGR crop to true B&W: bg-subtract → grayscale → threshold 128.

    All diff and line logic operates exclusively on the uint8 {0, 255} array
    returned here.
    """
    no_bg = remove_background(crop_bgr, bg_bgr)
    gray  = cv2.cvtColor(no_bg, cv2.COLOR_BGR2GRAY)
    _, bw = cv2.threshold(gray, BINARIZE_THRESHOLD, 255, cv2.THRESH_BINARY)
    return bw


# ---------------------------------------------------------------------------
# Step 2: Line finding
# ---------------------------------------------------------------------------


def find_lines(
    region: dict,
    debug_dir: Path | None = None,
    region_name: str = "region",
    frame: np.ndarray | None = None,
    bg_bgr: np.ndarray | None = None,
) -> LineMap:
    """Build a LineMap for a calibrated region.

    If region contains 'line_start_phase' (set by calibrate.py), use it
    directly — no frame or video access needed.

    If 'line_start_phase' is absent (legacy calibration), derive it via
    mod-GAME_LINE_STRIDE analysis on the provided frame (frame and bg_bgr
    must both be supplied in that case).

    Saves a debug PNG with line boundaries drawn in light blue if debug_dir
    is provided.
    """
    H = region["h"]
    W = region["w"]

    if "line_start_phase" in region:
        line_start_phase = region["line_start_phase"]
    else:
        # Legacy path: derive from frame
        if frame is None or bg_bgr is None:
            raise ValueError(
                f"[{region_name}] calibration has no line_start_phase — "
                "re-run calibrate.py, or supply frame and bg_bgr to find_lines()"
            )
        r        = region
        crop_bgr = frame[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]]
        bw_tmp   = process_frame(crop_bgr, bg_bgr)

        lit_per_row  = (bw_tmp > 0).sum(axis=1)
        avg_by_phase = np.array(
            [lit_per_row[p::GAME_LINE_STRIDE].mean() for p in range(GAME_LINE_STRIDE)]
        )
        zero_phases = [p for p in range(GAME_LINE_STRIDE) if avg_by_phase[p] < NEAR_ZERO_THRESH]
        if len(zero_phases) >= 2:
            line_start_phase = int((max(zero_phases) + 1) % GAME_LINE_STRIDE)
        else:
            sorted_phases    = sorted(range(GAME_LINE_STRIDE), key=lambda p: avg_by_phase[p])
            line_start_phase = int((max(sorted_phases[:2]) + 1) % GAME_LINE_STRIDE)
        log.warning(f"[{region_name}] derived line_start_phase={line_start_phase} from frame "
                    f"(re-run calibrate.py to store this permanently)")

    line_ys = [y for y in range(H) if y % GAME_LINE_STRIDE == line_start_phase and y + GLYPH_HEIGHT <= H]

    if debug_dir is not None:
        debug_dir.mkdir(parents=True, exist_ok=True)
        vis        = np.zeros((H, W, 3), dtype=np.uint8)
        light_blue = (230, 216, 173)  # BGR
        for y in line_ys:
            vis[y, :]                                 = light_blue
            vis[min(y + GLYPH_HEIGHT - 1, H - 1), :] = light_blue
        cv2.imwrite(str(debug_dir / f"linemap_{region_name}.png"), vis)

    lm = LineMap(line_ys=line_ys, line_start_phase=line_start_phase,
                 crop_height=H, crop_width=W)
    log.info(f"[{region_name}] {lm.n_lines} lines, phase {line_start_phase}")
    return lm


def get_nth_line(bw: np.ndarray, line_map: LineMap, n: int) -> np.ndarray:
    """Extract the nth text-line crop (up to GLYPH_HEIGHT rows tall)."""
    y = line_map.line_ys[n]
    return bw[y : min(y + GLYPH_HEIGHT, bw.shape[0]), :]


# ---------------------------------------------------------------------------
# Step 3: Frame diffing
# ---------------------------------------------------------------------------

def frame_diff_score(a: np.ndarray, b: np.ndarray) -> float:
    """Scale-invariant diff: lit pixels in absdiff / avg lit pixels in a and b."""
    diff_lit = int((cv2.absdiff(a, b) > 0).sum())
    avg_lit  = ((a > 0).sum() + (b > 0).sum()) / 2.0
    return diff_lit / avg_lit if avg_lit > 0 else 0.0


def frames_differ(
    prev_bw: np.ndarray,
    curr_bw: np.ndarray,
    line_map: LineMap,
    threshold: float = DIFF_THRESHOLD,
) -> bool:
    """Detect change by comparing the bottom text line of two processed frames.

    If the bottom lines match, checks up to 20 lines from the bottom to confirm
    the frames are truly identical (guards against bottom line being blank/static
    while upper content has changed).
    """
    n         = line_map.bottom_line_idx()
    prev_line = get_nth_line(prev_bw, line_map, n)
    curr_line = get_nth_line(curr_bw, line_map, n)
    if prev_line.shape[0] < 3 or curr_line.shape[0] < 3:
        return False
    if frame_diff_score(prev_line, curr_line) >= threshold:
        return True
    # Bottom line matched — scan up to 20 lines from the bottom to be sure.
    for i in range(1, min(20, n + 1)):
        prev_line = get_nth_line(prev_bw, line_map, n - i)
        curr_line = get_nth_line(curr_bw, line_map, n - i)
        if prev_line.shape[0] < 3 or curr_line.shape[0] < 3:
            continue
        if frame_diff_score(prev_line, curr_line) >= threshold:
            return True
    return False


# ---------------------------------------------------------------------------
# Progress bar
# ---------------------------------------------------------------------------

def _progress_bar(
    frame_number: int,
    start_frame: int,
    end_frame: int,
    elapsed: float,
    counts: dict[str, int],
    bar_width: int = 20,
) -> str:
    total   = max(1, end_frame - start_frame)
    done    = frame_number - start_frame
    pct     = done / total
    filled  = int(pct * bar_width)
    bar     = "█" * filled + "░" * (bar_width - filled)
    rate    = done / elapsed if elapsed > 0 else 0
    eta_s   = int((total - done) / rate) if rate > 0 else 0
    eta_str = f"{eta_s // 60:02d}:{eta_s % 60:02d}"
    counts_str = "  ".join(f"{n}: {c}" for n, c in counts.items())
    return (f"\r[{bar}] {pct:3.0%}  frame {frame_number}/{end_frame}"
            f"  {counts_str}  ETA {eta_str}")


# ---------------------------------------------------------------------------
# Step 4: Harvest video
# ---------------------------------------------------------------------------

def harvest_video(
    video_path: str,
    output_dir: Path,
    regions: dict[str, dict],
    bg_bgrs: dict[str, np.ndarray],
    start: float = 0.0,
    end: float | None = None,
    threshold: float = DIFF_THRESHOLD,
) -> dict[str, list[dict]]:
    """Scan video for log changes in all regions, saving one crop per change.

    Returns {region_name: manifest} where each manifest entry is:
        {"frame_number": int, "timestamp": str, "crop_path": str}
    """
    frames_dirs    = {name: output_dir / f"_frames_{name}" for name in regions}
    manifest_paths = {name: frames_dirs[name] / "_manifest.json" for name in regions}
    debug_dir      = output_dir / "_debug_harvest"

    # Early-exit if all manifests already exist
    if all(p.exists() for p in manifest_paths.values()):
        print("Skipping scan — all manifests already exist.")
        manifests = {}
        for name, mp in manifest_paths.items():
            with open(mp) as f:
                manifests[name] = json.load(f)
        return manifests

    for fd in frames_dirs.values():
        fd.mkdir(parents=True, exist_ok=True)

    cap_tmp      = cv2.VideoCapture(video_path)
    total_frames = int(cap_tmp.get(cv2.CAP_PROP_FRAME_COUNT))
    cap_tmp.release()

    # All regions share the same y/h alignment — derive line positions once.
    ref_name   = "local_chat" if "local_chat" in regions else next(iter(regions))
    ref_region = regions[ref_name]
    shared_lm  = find_lines(ref_region, debug_dir=None, region_name=ref_name)
    print(f"Line map: {shared_lm.n_lines} lines, phase {shared_lm.line_start_phase}")

    line_maps: dict[str, LineMap] = {}
    for name, region in regions.items():
        lm = LineMap(
            line_ys=shared_lm.line_ys,
            line_start_phase=shared_lm.line_start_phase,
            crop_height=shared_lm.crop_height,
            crop_width=region["w"],
        )
        line_maps[name] = lm
        # Write per-region debug PNG (width differs between regions)
        if debug_dir is not None:
            debug_dir.mkdir(parents=True, exist_ok=True)
            vis        = np.zeros((lm.crop_height, lm.crop_width, 3), dtype=np.uint8)
            light_blue = (230, 216, 173)
            for y in lm.line_ys:
                vis[y, :]                                    = light_blue
                vis[min(y + GLYPH_HEIGHT - 1, lm.crop_height - 1), :] = light_blue
            cv2.imwrite(str(debug_dir / f"linemap_{name}.png"), vis)
        linemap_path = frames_dirs[name] / "linemap.json"
        with open(linemap_path, "w") as f:
            json.dump(lm.to_dict(), f)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: cannot open video '{video_path}'")
        sys.exit(1)

    fps         = cap.get(cv2.CAP_PROP_FPS)
    start_frame = int(start * fps)
    end_frame   = int(end * fps) if end is not None else total_frames
    if start_frame > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    print(f"Scanning frames {start_frame}–{end_frame} "
          f"({start:.0f}s–{end_frame / fps:.0f}s)  "
          f"[threshold={threshold}]")

    manifests   = {name: [] for name in regions}
    prev_bw     = dict.fromkeys(regions)
    prev_small  = dict.fromkeys(regions)
    counts      = dict.fromkeys(regions, 0)

    frame_number = start_frame
    t_start      = time.time()

    while frame_number < end_frame:
        ret, frame = cap.read()
        if not ret:
            break

        for name, region in regions.items():
            r        = region
            crop_bgr = frame[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]]

            # Cheap pre-filter: downscaled raw-gray diff to skip process_frame on static frames.
            gray_small = cv2.resize(
                cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY),
                (crop_bgr.shape[1] // CHEAP_SCALE, crop_bgr.shape[0] // CHEAP_SCALE),
                interpolation=cv2.INTER_AREA,
            )
            if prev_small[name] is not None:
                moved = cv2.absdiff(gray_small, prev_small[name]) > CHEAP_PIXEL_DELTA
                if int(np.count_nonzero(moved)) < CHEAP_MIN_PIXELS:
                    prev_small[name] = gray_small
                    continue
            prev_small[name] = gray_small

            bw = process_frame(crop_bgr, bg_bgrs[name])

            if prev_bw[name] is None or frames_differ(
                prev_bw[name], bw, line_maps[name], threshold
            ):
                crop_path = str(frames_dirs[name] / f"{frame_number:06d}.png")
                cv2.imwrite(crop_path, bw)
                timestamp = format_timestamp(frame_number, fps)
                manifests[name].append({"frame_number": frame_number, "timestamp": timestamp, "crop_path": crop_path})
                counts[name] += 1

            prev_bw[name] = bw

        frame_number += 1

        if frame_number % PROGRESS_INTERVAL == 0 or frame_number == end_frame:
            bar = _progress_bar(
                frame_number, start_frame, end_frame,
                time.time() - t_start, counts,
            )
            print(bar, end="", flush=True)

    cap.release()
    print()  # newline after progress bar

    elapsed = time.time() - t_start
    summary = "  ".join(f"{n}: {len(manifests[n])} frames" for n in regions)
    print(f"Done in {elapsed:.1f}s — {summary}")

    for name, mp in manifest_paths.items():
        with open(mp, "w") as f:
            json.dump(manifests[name], f)

    return manifests


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Stage 1: harvest changed frames from gameplay video"
    )
    parser.add_argument("video")
    parser.add_argument("--calibration",    default=None,
                        help="Path to calibration.json (default: auto-detect)")
    parser.add_argument("--output-dir",     default=None)
    parser.add_argument("--start",          type=float, default=0.0)
    parser.add_argument("--end",            type=float, default=None)
    parser.add_argument("--clean",          action="store_true",
                        help="Delete previous _frames_* output before running")
    parser.add_argument("--diff-threshold", type=float, default=DIFF_THRESHOLD)
    parser.add_argument("--region", default=None,
                        help="Process only this region (e.g. local_chat or server_log)")
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = Path(args.output_dir) if args.output_dir else output_dir_for(video_name)

    # Resolve calibration path
    if args.calibration:
        cal_path = Path(args.calibration)
    elif (output_dir / "_calibration" / "calibration.json").exists():
        cal_path = output_dir / "_calibration" / "calibration.json"
    elif GLOBAL_CALIBRATION.exists():
        cal_path = GLOBAL_CALIBRATION
    else:
        cal_path = output_dir / "_calibration" / "calibration.json"  # for error message

    if not cal_path.exists():
        print(f"No calibration found at {cal_path}")
        print(f"Run first:  python calibrate.py {args.video}")
        sys.exit(1)

    print(f"Using calibration: {cal_path}")

    if args.clean and output_dir.exists():
        clean_names = [args.region] if args.region else ["local_chat", "server_log"]
        for name in clean_names:
            frames_dir = output_dir / f"_frames_{name}"
            if frames_dir.exists():
                shutil.rmtree(frames_dir)
        if not args.region:
            debug_dir = output_dir / "_debug_harvest"
            if debug_dir.exists():
                shutil.rmtree(debug_dir)
        print(f"Cleaned previous output in {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    cal     = load_calibration(str(cal_path))
    regions = {k: cal[k] for k in ("local_chat", "server_log") if k in cal}
    if args.region:
        if args.region not in regions:
            print(f"Error: region '{args.region}' not found in calibration")
            sys.exit(1)
        regions = {args.region: regions[args.region]}
    if not regions:
        print("Error: calibration must contain 'server_log' and/or 'local_chat'")
        sys.exit(1)

    cal_dir = output_dir / "_calibration"
    bg_bgrs: dict[str, np.ndarray] = {}
    for name in regions:
        per_video = cal_dir / f"bg_{name}.png"
        if per_video.exists():
            bg_bgrs[name] = cv2.imread(str(per_video))
            print(f"  bg template: {per_video}")
        else:
            # Blank background — no subtraction effect
            r = regions[name]
            bg_bgrs[name] = np.zeros((r["h"], r["w"], 3), dtype=np.uint8)
            print(f"  bg template: none (using blank for {name})")

    harvest_video(
        video_path=args.video,
        output_dir=output_dir,
        regions=regions,
        bg_bgrs=bg_bgrs,
        start=args.start,
        end=args.end,
        threshold=args.diff_threshold,
    )


if __name__ == "__main__":
    main()
