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
    tibiai harvest videos/<video>.mp4
    tibiai harvest videos/<video>.mp4 --start 60 --end 300 --clean
"""

import argparse
import json
import logging
import os
import shutil
import sys
import time
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np

from tibiai.core.video import Frame, gpu_can_decode, read_frames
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

# Cheap pre-filter: count brightness pixels at 1/4 scale that moved by more than
# CHEAP_PIXEL_DELTA; fewer than CHEAP_MIN_PIXELS of them → skip process_frame.
# Text appearing flips pixels by 100+ grey levels, so a single new line scores
# ~100 regardless of region size or how full the region is; H.264 noise on a
# static frame scores 0. A mean-over-the-region test cannot separate the two:
# its score scales with how much of the region is already occupied, so new lines
# in a mostly-empty region fall under any threshold that survives a busy one.
# The delta is on the decoder's luma, whose range is 16-235 rather than 0-255.
CHEAP_PIXEL_DELTA: int = 20
CHEAP_MIN_PIXELS: int = 20
CHEAP_SCALE: int = 4  # downscale factor for the cheap pre-filter

# Diff: bottom-line score at or above this → frame has changed
# Tuned via interactive investigation — see docs/dev_log.md
DIFF_THRESHOLD: float = 0.10

# avg lit pixels per mod-13 phase below this → treat as a gap row
NEAR_ZERO_THRESH: float = 1.0

# Progress bar update interval (frames)
PROGRESS_INTERVAL: int = 100

# Parallel scanning. The video splits into one contiguous frame range per
# worker, each with its own decoder seeked to its start — frames are numbered
# from their timestamps, so what everything downstream keys on is unaffected.
#
# A chunk cannot see the frames before it, so it re-scans WARMUP_FRAMES ahead
# of its range to rebuild the previous-frame state the change test needs, and
# emits nothing until its range proper begins. Without that, every chunk would
# report its first frame as a change.
WARMUP_FRAMES: int = 240      # 4s at 60fps
MIN_CHUNK_FRAMES: int = 2000  # below this, the warmup costs more than it saves

# One decoding session does not keep the graphics card busy; four do, and more
# add nothing.
GPU_WORKERS: int = 4

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Frame utilities — kept local so this stage has no OCR-engine dependency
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
    b, g, r = cv2.split(cv2.absdiff(frame[:h, :w], bg[:h, :w]))
    keep    = np.full(frame.shape[:2], 255, np.uint8)   # outside the template, keep all
    keep[:h, :w] = cv2.threshold(cv2.max(cv2.max(b, g), r),
                                 BG_DIFF_THRESHOLD, 255, cv2.THRESH_BINARY)[1]
    return cv2.bitwise_and(frame, frame, mask=keep)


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

def default_workers() -> int:
    """Half the cores, capped at 8, when the processor does the decoding.

    Each worker runs its own decoder, so this is bounded by memory bandwidth
    and disk long before it is bounded by cores; past a handful of workers the
    curve flattens. Half leaves the machine usable while a hunt is scanning.
    """
    return max(1, min(8, (os.cpu_count() or 2) // 2))


def _scan_range(
    frames: Iterable[Frame],
    *,
    regions: dict[str, dict],
    bg_bgrs: dict[str, np.ndarray],
    line_maps: dict[str, "LineMap"],
    frames_dirs: dict[str, Path],
    threshold: float,
    fps: float,
    emit_from: int,
    end_frame: int,
    counts: dict[str, int] | None = None,
    on_frame=None,
) -> dict[str, list[dict]]:
    """Scan `frames` up to `end_frame`, saving one crop per change.

    Frames below ``emit_from`` are scanned but not written: that is the warmup a
    parallel chunk needs to rebuild the previous-frame state before its own
    range starts. Both the sequential and the parallel paths run this same loop,
    so the two cannot drift apart.
    """
    manifests  = {name: [] for name in regions}
    prev_bw    = dict.fromkeys(regions)
    prev_small = dict.fromkeys(regions)

    for frame in frames:
        frame_number = frame.number
        if frame_number >= end_frame:
            break
        luma = frame.luma()

        for name, region in regions.items():
            r   = region
            box = np.s_[r["y"] : r["y"] + r["h"], r["x"] : r["x"] + r["w"]]

            # Cheap pre-filter: downscaled brightness diff to skip process_frame on static frames.
            # Whole blocks only: OpenCV averages those many times faster than uneven ones.
            sh, sw = r["h"] // CHEAP_SCALE, r["w"] // CHEAP_SCALE
            gray_small = cv2.resize(
                luma[box][: sh * CHEAP_SCALE, : sw * CHEAP_SCALE], (sw, sh),
                interpolation=cv2.INTER_AREA,
            )
            if prev_small[name] is not None:
                moved = cv2.absdiff(gray_small, prev_small[name]) > CHEAP_PIXEL_DELTA
                if int(np.count_nonzero(moved)) < CHEAP_MIN_PIXELS:
                    prev_small[name] = gray_small
                    continue
            prev_small[name] = gray_small

            bw = process_frame(frame.bgr()[box], bg_bgrs[name])

            changed = prev_bw[name] is None or frames_differ(
                prev_bw[name], bw, line_maps[name], threshold
            )
            if changed and frame_number >= emit_from:
                crop_path = str(frames_dirs[name] / f"{frame_number:06d}.png")
                cv2.imwrite(crop_path, bw)
                manifests[name].append({
                    "frame_number": frame_number,
                    "timestamp": format_timestamp(frame_number, fps),
                    "crop_path": crop_path,
                })
                if counts is not None:
                    counts[name] += 1

            prev_bw[name] = bw

        if on_frame is not None:
            on_frame(frame_number + 1)

    return manifests


# Set once per worker process by _chunk_init, so the parent can read progress
# without routing every frame through a queue.
_PROGRESS = None


def _chunk_init(progress) -> None:
    global _PROGRESS
    _PROGRESS = progress
    # Each worker gets one core's worth of OpenCV. Left at the default, 8
    # workers would each spawn as many threads as there are cores and spend
    # the gain on contention.
    cv2.setNumThreads(1)


def _scan_chunk(spec: dict) -> dict[str, list[dict]]:
    """Scan one contiguous frame range in a worker process."""
    idx = spec["index"]

    def _tick(frame_number: int) -> None:
        if _PROGRESS is not None and frame_number % PROGRESS_INTERVAL == 0:
            _PROGRESS[idx] = frame_number - spec["emit_from"]

    # One thread each: the processes are the parallelism. FFmpeg's default is a
    # thread per core in every worker.
    manifests = _scan_range(
        read_frames(spec["video_path"], spec["scan_from"], gpu=spec["gpu"], threads=1),
        regions=spec["regions"], bg_bgrs=spec["bg_bgrs"],
        line_maps=spec["line_maps"], frames_dirs=spec["frames_dirs"],
        threshold=spec["threshold"], fps=spec["fps"],
        emit_from=spec["emit_from"], end_frame=spec["end_frame"], on_frame=_tick,
    )
    if _PROGRESS is not None:
        _PROGRESS[idx] = spec["end_frame"] - spec["emit_from"]
    return manifests


def _scan_parallel(
    video_path: str,
    regions: dict[str, dict],
    bg_bgrs: dict[str, np.ndarray],
    line_maps: dict[str, "LineMap"],
    frames_dirs: dict[str, Path],
    threshold: float,
    fps: float,
    start_frame: int,
    end_frame: int,
    workers: int,
    gpu: bool,
) -> dict[str, list[dict]]:
    """Split the range across processes and merge their manifests in frame order."""
    total  = end_frame - start_frame
    bounds = [start_frame + (total * i) // workers for i in range(workers)]
    bounds.append(end_frame)

    specs = []
    for i in range(workers):
        emit_from = bounds[i]
        specs.append({
            "index": i, "video_path": video_path,
            "scan_from": max(start_frame, emit_from - (WARMUP_FRAMES if i else 0)),
            "emit_from": emit_from, "end_frame": bounds[i + 1],
            "regions": regions, "bg_bgrs": bg_bgrs, "line_maps": line_maps,
            "frames_dirs": frames_dirs, "threshold": threshold, "fps": fps,
            "gpu": gpu,
        })

    print(f"Scanning with {workers} workers "
          f"({total // workers} frames each, {WARMUP_FRAMES} warmup)")

    # Spawned, not forked: a forked process cannot use the graphics card once
    # its parent has.
    ctx      = get_context("spawn")
    progress = ctx.Array("l", workers)
    merged: dict[str, list[dict]] = {name: [] for name in regions}
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=_chunk_init,
                             initargs=(progress,)) as pool:
        futures = [pool.submit(_scan_chunk, spec) for spec in specs]
        pending = set(futures)
        while pending:
            done_now, pending = _wait_briefly(pending)
            scanned = start_frame + sum(progress)
            counts  = {n: len(merged[n]) for n in regions}
            for fut in done_now:
                for name, entries in fut.result().items():
                    merged[name].extend(entries)
            counts = {n: len(merged[n]) for n in regions}
            print(_progress_bar(min(scanned, end_frame), start_frame, end_frame,
                                time.time() - t0, counts),
                  end="", flush=True)
    print()

    for name in merged:
        merged[name].sort(key=lambda e: e["frame_number"])
    return merged


def _wait_briefly(pending):
    """Split `pending` into (finished, still-running), waiting up to a beat."""
    from concurrent.futures import FIRST_COMPLETED, wait
    return wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)


def harvest_video(
    video_path: str,
    output_dir: Path,
    regions: dict[str, dict],
    bg_bgrs: dict[str, np.ndarray],
    start: float = 0.0,
    end: float | None = None,
    threshold: float = DIFF_THRESHOLD,
    workers: int | None = 1,
    gpu: bool | None = False,
) -> dict[str, list[dict]]:
    """Scan video for log changes in all regions, saving one crop per change.

    ``workers`` > 1 splits the frame range into that many contiguous chunks and
    scans them in separate processes. Each chunk decodes its own range, so the
    work divides cleanly; see WARMUP_FRAMES for how chunk boundaries are kept
    from inventing changes. None picks a number to suit the decoder.

    ``gpu`` decodes on the graphics card; None uses it if it can.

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

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        print(f"Error: cannot open video '{video_path}'")
        sys.exit(1)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps          = cap.get(cv2.CAP_PROP_FPS)
    cap.release()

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

    start_frame = int(start * fps)
    end_frame   = min(int(end * fps), total_frames) if end is not None else total_frames

    if gpu is None:
        gpu = gpu_can_decode(video_path)
    if workers is None:
        workers = GPU_WORKERS if gpu else default_workers()
    print(f"Decoding on the {'graphics card' if gpu else 'processor'}")

    print(f"Scanning frames {start_frame}–{end_frame} "
          f"({start:.0f}s–{end_frame / fps:.0f}s)  "
          f"[threshold={threshold}]")

    t_start = time.time()
    if workers > 1:
        manifests = _scan_parallel(
            video_path, regions, bg_bgrs, line_maps, frames_dirs,
            threshold, fps, start_frame, end_frame, workers, gpu,
        )
    else:
        counts = dict.fromkeys(regions, 0)

        def _report(frame_number: int) -> None:
            if frame_number % PROGRESS_INTERVAL == 0 or frame_number == end_frame:
                print(_progress_bar(frame_number, start_frame, end_frame,
                                    time.time() - t_start, counts),
                      end="", flush=True)

        manifests = _scan_range(
            read_frames(video_path, start_frame, gpu=gpu),
            regions=regions, bg_bgrs=bg_bgrs, line_maps=line_maps,
            frames_dirs=frames_dirs, threshold=threshold, fps=fps,
            emit_from=start_frame, end_frame=end_frame,
            counts=counts, on_frame=_report,
        )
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
    parser.add_argument("--workers", type=int, default=None,
                        help="Processes to scan with (default: 4 on the graphics card, "
                             "else half the cores, capped at 8; 1 scans sequentially)")
    parser.add_argument("--no-gpu", action="store_true",
                        help="Decode on the processor even if the graphics card could")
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
        print(f"Run first:  tibiai calibrate {args.video}")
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
        workers=args.workers,
        gpu=False if args.no_gpu else None,
    )


if __name__ == "__main__":
    main()
