"""
Overlap detection and canonical cropping — Stage 2 of the pipeline.

Reads the B&W frame crops and linemap produced by frame_harvesting.py, detects
how many new log lines appeared between consecutive frames, and saves one
canonical crop per event to _crops_<region>/.

Canonical crop format: contains only the new lines, padded with exactly 1 gap
pixel on top and 1 on bottom.  Text lines are therefore always at pixel rows
1, 14, 27, ... (1 + n * GAME_LINE_STRIDE) — predictable for downstream OCR.

Output manifest: [(frame_number, n_new_lines, timestamp, crop_path), ...]
  n_new_lines = None  →  full scroll (no detectable overlap with previous frame)
  n_new_lines = int   →  number of new lines that appeared
  covered = true      →  part of the window was covered; matched line by line

Usage:
    tibiai crops videos/<video>.mp4
    tibiai crops videos/<video>.mp4 --clean
"""

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from tibiai.paths import output_dir as output_dir_for
from tibiai.pipeline.frame_harvesting import PROGRESS_INTERVAL, LineMap, progress_bar

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GAME_LINE_STRIDE: int = 13
GLYPH_HEIGHT: int = 11

# Thresholds from extract_log.find_overlap — preserved verbatim
MIN_OVERLAP_SIMILARITY: float = 80.0  # % — below this → no match
OVERLAP_WITHIN_PCT: float = 2.0  # % — tie-breaking tolerance (unused here,
# kept for parity and future extension)

# Matching line by line, for a window that is partly covered. Two lines are the
# same when this share of their lit pixels coincide.
SAME_LINE: float = 0.95
# Unrelated frames share up to a fifth of their lines by chance ("You gained 22
# mana."); frames that really overlap shared 60% or more on every hunt checked.
MIN_SHARED_LINES: int = 3
MIN_SHARED_PART: float = 0.6


# ---------------------------------------------------------------------------
# Similarity metric  (identical to extract_log.find_overlap internals)
# ---------------------------------------------------------------------------


def _similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Pixel similarity [0–100%] over the union of lit pixels in a and b.

    100% = identical on all text pixels; 0% = completely different.
    Returns 100.0 when both arrays are blank (no text to compare).
    """
    mask = (a > 0) | (b > 0)
    n = int(mask.sum())
    if n == 0:
        return 100.0
    mean_diff = float(cv2.absdiff(a, b)[mask].mean())
    return 100.0 - (mean_diff / 255.0 * 100.0)


# ---------------------------------------------------------------------------
# Core algorithm
# ---------------------------------------------------------------------------


def _get_line(bw: np.ndarray, line_map: LineMap, n: int) -> np.ndarray:
    """Extract line n (0-indexed) as a pixel strip of height ≤ GLYPH_HEIGHT."""
    y = line_map.line_ys[n]
    return bw[y : min(y + GLYPH_HEIGHT, bw.shape[0]), :]


def find_new_lines(
    prev_bw: np.ndarray,
    curr_bw: np.ndarray,
    line_map: LineMap,
) -> int | None:
    """Detect how many new lines appeared in curr relative to prev.

    Returns:
        int   — number of new lines (≥ 1)
        None  — full scroll: no detectable overlap

    Algorithm:
        Step 1 — single-line probe: compare the last line of prev against each
        line of curr (except the last, which must be new), scanning from the
        bottom up.  The last line of prev should appear one position higher in
        curr for every new line that scrolled in.

        Step 2 — wide block check: on a probe hit, compare the full claimed
        overlap region (last k+1 lines of prev vs first k+1 lines of curr).
        If the block also matches we have confirmed the scroll amount.
        If not, it's a false positive (e.g. a repeated identical message) and
        we continue the probe scan downward.
    """
    n_lines = line_map.n_lines
    prev_last = _get_line(prev_bw, line_map, n_lines - 1)

    for k in range(n_lines - 2, -1, -1):
        curr_line = _get_line(curr_bw, line_map, k)

        if _similarity(prev_last, curr_line) < MIN_OVERLAP_SIMILARITY:
            continue

        # Probe hit at line k — n_new new lines if confirmed
        n_new = n_lines - 1 - k

        # Wide check: prev[n_new .. n_lines-1]  vs  curr[0 .. k]
        y_prev_start = line_map.line_ys[n_new]
        y_prev_end = min(prev_bw.shape[0], line_map.line_ys[-1] + GLYPH_HEIGHT)
        y_curr_start = line_map.line_ys[0]
        y_curr_end = min(curr_bw.shape[0], line_map.line_ys[k] + GLYPH_HEIGHT)

        prev_block = prev_bw[y_prev_start:y_prev_end, :]
        curr_block = curr_bw[y_curr_start:y_curr_end, :]

        if _similarity(prev_block, curr_block) >= MIN_OVERLAP_SIMILARITY:
            return n_new
        # else: false positive — identical message repeated; keep scanning

    return None  # full scroll


def line_pixels(bw: np.ndarray, line_ys: list[int]) -> np.ndarray:
    """Return one flat row of 0/1 pixels per text line."""
    bw = np.pad(bw, ((0, GLYPH_HEIGHT), (0, 0)))
    return np.stack([bw[y : y + GLYPH_HEIGHT].ravel() > 128 for y in line_ys]).astype(np.float32)


def find_shared_lines(prev_bw: np.ndarray, curr_bw: np.ndarray, line_ys: list[int]) -> list[int]:
    """Find the lines of curr that prev already showed, one line at a time.

    find_new_lines() compares the overlap as one block, so a game window over
    part of the chat hides an overlap that is plain to see in the other lines.
    Returns line indices into curr, or [] if the frames do not overlap.
    """
    prev, curr = line_pixels(prev_bw, line_ys), line_pixels(curr_bw, line_ys)
    both = prev @ curr.T
    either = prev.sum(axis=1)[:, None] + curr.sum(axis=1)[None] - both
    same = both > SAME_LINE * np.maximum(either, 1)

    # Scrolling by s moves line i + s of prev to line i of curr.
    n = len(line_ys)
    scroll = max(range(n), key=lambda s: np.count_nonzero(np.diagonal(same[s:])))
    shared = np.flatnonzero(np.diagonal(same[scroll:]))
    comparable = np.count_nonzero(prev.any(axis=1)[scroll:] & curr.any(axis=1)[: n - scroll])
    if len(shared) >= MIN_SHARED_LINES and len(shared) >= MIN_SHARED_PART * comparable:
        return shared.tolist()
    return []


# ---------------------------------------------------------------------------
# Canonical crop
# ---------------------------------------------------------------------------


def make_canonical_crop(
    bw: np.ndarray,
    line_map: LineMap,
    n_new: int | None,
) -> np.ndarray:
    """Extract a canonical crop from bw containing exactly the new lines.

    Padded with 1 gap pixel on top and bottom so text lines are always at
    pixel rows 1, 14, 27, ... (1 + n * GAME_LINE_STRIDE) in the output.

    n_new=None means full scroll: take all lines.
    """
    first_line = (line_map.n_lines - n_new) if n_new is not None else 0
    y_top = max(0, line_map.line_ys[first_line] - 1)
    y_bottom = min(bw.shape[0], line_map.line_ys[-1] + GLYPH_HEIGHT + 1)
    return bw[y_top:y_bottom, :]


# ---------------------------------------------------------------------------
# Main processing
# ---------------------------------------------------------------------------


def process_manifests(
    output_dir: Path,
    regions: list[str],
    clean: bool = False,
) -> dict[str, list[tuple]]:
    """Run overlap detection for all regions and write _crops_* output.

    Returns {region_name: manifest} where each entry is:
        {"frame_number": int, "n_new_lines": int | None, "timestamp": str, "crop_path": str}
    """
    crops_dirs = {name: output_dir / f"_crops_{name}" for name in regions}
    manifest_paths = {name: crops_dirs[name] / "_manifest.json" for name in regions}

    if clean:
        for d in crops_dirs.values():
            if d.exists():
                shutil.rmtree(d)

    # Skip if all manifests already exist
    if all(p.exists() for p in manifest_paths.values()):
        print("Skipping — all _crops_* manifests already exist.")
        result = {}
        for name, mp in manifest_paths.items():
            with open(mp) as f:
                result[name] = json.load(f)
        return result

    for d in crops_dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    all_manifests: dict[str, list[dict]] = {}

    # One progress bar over all the regions.
    frame_manifests = [output_dir / f"_frames_{n}" / "_manifest.json" for n in regions]
    total = sum(len(json.loads(p.read_text())) for p in frame_manifests if p.exists())
    n_read = 0
    t_start = time.time()

    for name in regions:
        frames_dir = output_dir / f"_frames_{name}"

        # Load Stage 1 manifest
        frames_manifest_path = frames_dir / "_manifest.json"
        if not frames_manifest_path.exists():
            print(
                f"  [{name}] No _frames_* manifest found at {frames_manifest_path} — skipping"
            )
            all_manifests[name] = []
            continue

        with open(frames_manifest_path) as f:
            frames_manifest = json.load(f)

        # Load LineMap saved by frame_harvesting
        linemap_path = frames_dir / "linemap.json"
        if not linemap_path.exists():
            print(f"  [{name}] No linemap.json found at {linemap_path} — skipping")
            print("         Re-run frame_harvesting.py to generate it.")
            all_manifests[name] = []
            continue

        with open(linemap_path) as f:
            line_map = LineMap.from_dict(json.load(f))

        print(
            f"  [{name}] {len(frames_manifest)} frames, {line_map.n_lines} lines/frame"
        )

        manifest: list[dict] = []
        prev_bw: np.ndarray | None = None

        for entry in frames_manifest:
            n_read += 1
            if n_read % PROGRESS_INTERVAL == 0 or n_read == total:
                print(progress_bar(n_read, 0, total, time.time() - t_start, {}),
                      end="", flush=True)
            frame_num, timestamp, crop_path = (
                entry["frame_number"],
                entry["timestamp"],
                entry["crop_path"],
            )
            curr_bw = cv2.imread(crop_path, cv2.IMREAD_GRAYSCALE)
            if curr_bw is None:
                print(f"  [{name}] Warning: could not read {crop_path} — skipping")
                continue

            covered = False
            if prev_bw is None:
                n_new = None  # first frame: full crop by definition
            else:
                n_new = find_new_lines(prev_bw, curr_bw, line_map)
                if n_new is None and (shared := find_shared_lines(prev_bw, curr_bw, line_map.line_ys)):
                    covered = True
                    n_new = line_map.n_lines - 1 - shared[-1]   # everything below them

            prev_bw = curr_bw
            if n_new == 0:   # only the cover changed
                continue

            canonical = make_canonical_crop(curr_bw, line_map, n_new)
            out_path = str(crops_dirs[name] / f"{frame_num:06d}.png")
            cv2.imwrite(out_path, canonical)
            manifest.append(
                {
                    "frame_number": frame_num,
                    "n_new_lines": n_new,
                    "timestamp": timestamp,
                    "crop_path": out_path,
                    **({"covered": True} if covered else {}),
                }
            )
        print()  # newline after progress bar

        # Save manifest
        with open(manifest_paths[name], "w") as f:
            json.dump(manifest, f)

        n_full = sum(1 for e in manifest if e["n_new_lines"] is None)
        n_part = len(manifest) - n_full
        print(
            f"  [{name}] Done — {len(manifest)} crops "
            f"({n_full} full scroll, {n_part} partial)"
        )
        all_manifests[name] = manifest

    return all_manifests


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Stage 2: overlap detection and canonical cropping"
    )
    parser.add_argument(
        "video", help="Path to the video file (used to resolve output dir)"
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Output directory (default: output/<video_name>/)",
    )
    parser.add_argument(
        "--calibration",
        default=None,
        help="Ignored — calibration is not needed for this stage. "
        "Accepted for CLI parity.",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Delete previous _crops_* output before running "
        "(never touches _frames_*)",
    )
    parser.add_argument(
        "--regions",
        nargs="+",
        metavar="REGION",
        help="Only process these regions (e.g. --regions local_chat). "
        "Default: all discovered _frames_* folders.",
    )
    args = parser.parse_args()

    video_name = Path(args.video).stem
    output_dir = (
        Path(args.output_dir) if args.output_dir else output_dir_for(video_name)
    )

    if not output_dir.exists():
        print(f"Output directory not found: {output_dir}")
        print(f"Run first:  tibiai harvest {args.video}")
        sys.exit(1)

    # Discover regions from _frames_* folders
    discovered = sorted(
        d.name[len("_frames_") :]
        for d in output_dir.iterdir()
        if d.is_dir() and d.name.startswith("_frames_")
    )
    if not discovered:
        print(f"No _frames_* folders found in {output_dir}")
        print(f"Run first:  tibiai harvest {args.video}")
        sys.exit(1)

    if args.regions:
        unknown = [r for r in args.regions if r not in discovered]
        if unknown:
            print(f"Unknown region(s): {', '.join(unknown)}")
            print(f"Available: {', '.join(discovered)}")
            sys.exit(1)
        regions = args.regions
    else:
        regions = discovered

    print(f"Output dir: {output_dir}")
    print(f"Regions:    {', '.join(regions)}")

    process_manifests(output_dir, regions, clean=args.clean)


if __name__ == "__main__":
    main()
