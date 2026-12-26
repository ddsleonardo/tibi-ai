"""
Full skips: harvested frames that share no lines with the one before.

`overlap_crops` marks them with ``n_new_lines: None`` and then keeps every line
on screen. This module says what each one most likely was:

    "lost"     — both windows full and nothing in common. The chat turned over
                 completely, so lines in between may never have been seen.
    "cleared"  — a window was not full: cleared, covered, or just opened.
    "covered"  — not a full skip: something covered part of the window, and
                 cropping matched the rest and kept only the new lines.
    "repeated" — the same, cropped before it could do that: every line was kept,
                 so they are read twice. Cropping again fixes it.
    "unknown"  — a frame's image is no longer on disk.
"""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np

from tibiai import paths
from tibiai.pipeline.overlap_crops import find_shared_lines, line_pixels

REGIONS = ("server_log", "local_chat")


def compare(before: np.ndarray, after: np.ndarray, line_ys: list[int]) -> tuple[str, list[int]]:
    """Return the kind of skip, and which lines of `after` were already in `before`."""
    if shared := find_shared_lines(before, after, line_ys):
        return "repeated", shared
    full = all(line_pixels(bw, line_ys).any(axis=1).all() for bw in (before, after))
    return ("lost" if full else "cleared"), []


def _region_skips(stem: str, region: str) -> dict | None:
    video_dir = paths.output_dir(stem)
    frames_dir = video_dir / f"_frames_{region}"
    manifest_path = video_dir / f"_crops_{region}" / "_manifest.json"
    linemap_path = frames_dir / "linemap.json"
    if not manifest_path.exists() or not linemap_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text())
    # Frames without new lines are not in the crops manifest, so look here for
    # what came before.
    harvested = json.loads((frames_dir / "_manifest.json").read_text())
    previous = {b["frame_number"]: a for a, b in pairwise(harvested)}
    linemap = json.loads(linemap_path.read_text())
    line_ys = linemap["line_ys"]

    def frame(entry: dict) -> tuple[dict, np.ndarray | None]:
        path = frames_dir / f"{entry['frame_number']:06d}.png"
        bw = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE) if path.exists() else None
        return {
            "frame": entry["frame_number"],
            "timestamp": entry["timestamp"],
            "lines": [] if bw is None else np.flatnonzero(line_pixels(bw, line_ys).any(axis=1)).tolist(),
            "image_url": f"/api/output/{quote(stem)}/{frames_dir.name}/{path.name}",
        }, bw

    skips = []
    for entry in manifest:
        covered = entry.get("covered", False)
        # The first frame has nothing before it, so it is not a skip.
        if (entry["n_new_lines"] is not None and not covered) or entry["frame_number"] not in previous:
            continue
        prev = previous[entry["frame_number"]]
        (before, bw_before), (after, bw_after) = frame(prev), frame(entry)
        kind, repeated = ("unknown", []) if bw_before is None or bw_after is None \
            else compare(bw_before, bw_after, line_ys)
        if covered:
            kind = "covered"
        skips.append({"kind": kind, "before": before, "after": after, "repeated": repeated,
                      "new": len(line_ys) - 1 - repeated[-1] if repeated else None})
    return {"region": region, "frames": len(manifest), "line_ys": line_ys,
            "width": linemap["crop_width"], "height": linemap["crop_height"], "skips": skips}


def build(video: str) -> list[dict]:
    """Return every cropped region's full skips. Empty until the crops exist."""
    return [r for region in REGIONS if (r := _region_skips(Path(video).stem, region))]
