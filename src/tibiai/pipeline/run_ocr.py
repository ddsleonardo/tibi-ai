"""
run_ocr.py — OCR Stage: read canonical crops, produce structured log JSON.

This is Stage 3 of the pipeline (after frame_harvesting.py and overlap_crops.py).
It reads the B&W canonical crops written by overlap_crops.py, OCRs each one
line-by-line using the template-matching engine in ocr.py, and writes a
structured JSON log for each region.

Input
-----
  output/<video>/_crops_<region>/_manifest.json
  output/<video>/_crops_<region>/<frame>.png   (B&W canonical crops)

Output
------
  output/<video>/server_log.json
  output/<video>/local_chat.json

Canonical crop layout (from overlap_crops.py)
----------------------------------------------
Text lines are always at pixel rows 1, 14, 27, ... (= 1 + n × 13) in the
canonical crop. Each crop contains exactly n_new_lines text rows, padded with
1 pixel of black on top and bottom.

Usage
-----
    python run_ocr.py videos/prison_minus3_pt1.mp4
    python run_ocr.py videos/prison_minus3_pt1.mp4 --region server_log
    python run_ocr.py videos/prison_minus3_pt1.mp4 --workers 4
"""

from __future__ import annotations

import argparse
import json
import re
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import cpu_count
from pathlib import Path

import cv2
import numpy as np

from tibiai.core import ocr as ocr_mod
from tibiai.paths import output_dir as output_dir_for

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Map region name → output JSON filename.
_OUTPUT_NAMES = {
    "server_log": "server_log.json",
    "local_chat": "local_chat.json",
}

# Regex for a Tibia game timestamp at the start of a line (e.g. "14:32").
_GAME_TS_RE = re.compile(r'^\d{1,2}:\d{2}')


# ---------------------------------------------------------------------------
# OCR helpers
# ---------------------------------------------------------------------------

def _ocr_canonical_crop(
    bw: np.ndarray,
    n_new_lines: int | None,
    glyphs: list,
    word_glyphs: list,
) -> list[tuple[str, int, bool]]:
    """OCR a B&W canonical crop from overlap_crops.py.

    The canonical format guarantees text lines at rows 1, 14, 27, ...
    (= 1 + n × GAME_LINE_STRIDE).  n_new_lines tells us how many lines the
    crop contains; None means a full scroll (all lines visible in the region).

    Returns a list of (text, first_x, is_continuation) tuples — one per
    non-empty line — in top-to-bottom order.
    """
    results = []
    stride = ocr_mod.GAME_LINE_STRIDE
    h = bw.shape[0]

    # Determine how many lines to read.
    # The crop height is: 1 (top pad) + n_lines × 13 + 1 (bottom pad) − 13 + 11
    # but it's easier to just scan rows 1, 14, 27, ... until we exceed the image.
    y = 1   # first text line starts at row 1 in a canonical crop
    while y + ocr_mod.GLYPH_HEIGHT <= h:
        line_strip = bw[y : y + ocr_mod.GLYPH_HEIGHT, :]
        is_cont = ocr_mod.is_continuation_line(line_strip)
        text, first_x = ocr_mod.ocr_line(line_strip, glyphs, word_glyphs)
        if text.strip():
            results.append((text, first_x, is_cont))
        y += stride

    return results


def _ocr_job(crop_path: str, glyphs: list, word_glyphs: list,
             n_new_lines: int | None) -> list[tuple[str, int, bool]]:
    """Worker function: load one canonical crop and OCR it.

    Runs in a subprocess via ProcessPoolExecutor.  All arguments must be
    picklable — numpy arrays (glyphs) are fine; Path objects are not, so
    crop_path is a plain string.
    """
    bw = cv2.imread(crop_path, cv2.IMREAD_GRAYSCALE)
    if bw is None:
        return []
    return _ocr_canonical_crop(bw, n_new_lines, glyphs, word_glyphs)


# ---------------------------------------------------------------------------
# Entry assembly
# ---------------------------------------------------------------------------

def assemble_entries(
    manifest: list[dict],
    ocr_results: list[list[tuple[str, int, bool]]],
    join_continuations: bool = True,
) -> list[dict]:
    """Build structured log entries from OCR results.

    Parameters
    ----------
    manifest        : list of manifest dicts from _manifest.json.
    ocr_results     : parallel list of per-crop OCR results.
    join_continuations : if True (server_log), lines that start with a game
        timestamp are new entries; continuation lines are appended. If False
        (local_chat), every non-empty line starts a new entry.

    Returns
    -------
    List of dicts with keys: timestamp, frame, line, text, status.
    status = "new"  if n_new_lines is not None (partial scroll)
    status = "full" if n_new_lines is None     (full scroll)
    """
    entries = []
    for entry, lines in zip(manifest, ocr_results, strict=True):
        frame_num   = entry["frame_number"]
        n_new       = entry["n_new_lines"]
        timestamp   = entry["timestamp"]
        status      = "new" if n_new is not None else "full"
        found_ts    = False

        for line_num, (text, first_x, is_cont) in enumerate(lines, start=1):
            text = text.strip()
            if not text:
                continue

            if join_continuations:
                # Use pixel-level continuation flag from ocr.py; fall back to
                # timestamp regex for lines where no glyph was matched (first_x == -1).
                if first_x == -1:
                    is_continuation = not _GAME_TS_RE.match(text)
                else:
                    is_continuation = is_cont

                if is_continuation:
                    # Append to the previous entry if one exists in this crop.
                    if found_ts and entries:
                        entries[-1]["text"] += " " + text
                    # else: orphan continuation at the top of a crop — discard.
                    continue

            found_ts = True
            entries.append({
                "timestamp": timestamp,
                "frame":     frame_num,
                "line":      line_num,
                "text":      text,
                "status":    status,
            })

    return entries


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run_ocr(
    video_path: str,
    regions: list[str],
    workers: int | None = None,
) -> None:
    """OCR all canonical crops for the given regions of a video.

    Reads _crops_<region>/_manifest.json, OCRs in parallel, writes JSON.
    """
    video_name = Path(video_path).stem
    output_dir = output_dir_for(video_name)

    # Load per-video glyph blacklist (if any).
    blacklist_path = output_dir / "_word_glyphs" / "blacklist.json"
    blacklist: set[str] = set()
    if blacklist_path.exists():
        with open(blacklist_path) as f:
            blacklist = set(json.load(f))

    # Load glyphs once — shared across all regions.
    print("Loading glyphs...")
    glyphs      = ocr_mod.prepare_glyphs()
    word_glyphs = ocr_mod.load_word_glyphs(blacklist=blacklist or None)
    if blacklist:
        print(f"  Blacklisting {len(blacklist)} word glyph(s): {sorted(blacklist)}")
    print(f"  {len(glyphs)} character glyphs, {len(word_glyphs)} word glyphs")

    n_workers = workers or cpu_count()

    for region in regions:
        crops_dir     = output_dir / f"_crops_{region}"
        manifest_path = crops_dir / "_manifest.json"

        if not manifest_path.exists():
            print(f"\nSkipping '{region}': manifest not found at {manifest_path}")
            print(f"  Run: python overlap_crops.py {video_path}")
            continue

        with open(manifest_path) as f:
            manifest = json.load(f)

        print(f"\nRegion: {region}  ({len(manifest)} crops)")

        # OCR all crops in parallel.
        t0 = time.time()
        ocr_results = [None] * len(manifest)
        completed   = 0

        with ProcessPoolExecutor(max_workers=n_workers) as pool:
            futures = {}
            for idx, entry in enumerate(manifest):
                fut = pool.submit(
                    _ocr_job,
                    entry["crop_path"],
                    glyphs,
                    word_glyphs,
                    entry["n_new_lines"],
                )
                futures[fut] = idx

            for future in as_completed(futures):
                idx = futures[future]
                ocr_results[idx] = future.result()
                completed += 1
                if completed % 50 == 0 or completed == len(manifest):
                    elapsed = time.time() - t0
                    rate    = completed / elapsed if elapsed > 0 else 0
                    eta     = (len(manifest) - completed) / rate if rate > 0 else 0
                    print(
                        f"  {completed}/{len(manifest)} "
                        f"({completed * 100 // len(manifest)}%) "
                        f"— {elapsed:.0f}s elapsed — ~{eta:.0f}s remaining"
                    )

        print(f"  OCR complete in {time.time() - t0:.1f}s")

        join = (region == "server_log")
        entries = assemble_entries(manifest, ocr_results, join_continuations=join)

        out_name = _OUTPUT_NAMES.get(region, f"{region}.json")
        out_path = output_dir / out_name
        with open(out_path, "w") as f:
            json.dump(entries, f, indent=2)
        print(f"  {len(entries)} entries → {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="OCR canonical crops produced by overlap_crops.py.",
    )
    parser.add_argument("video", help="Path to the video file")
    parser.add_argument(
        "--region",
        action="append",
        dest="regions",
        metavar="NAME",
        help="Region(s) to process (default: server_log local_chat). "
             "Repeat to specify multiple: --region server_log --region local_chat",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Number of parallel OCR worker processes (default: cpu_count)",
    )
    args = parser.parse_args()

    regions = args.regions or ["server_log", "local_chat"]
    run_ocr(args.video, regions, workers=args.workers)


if __name__ == "__main__":
    main()
