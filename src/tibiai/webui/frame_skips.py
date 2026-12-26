"""
Full skips: harvested frames that share no lines with the one before.

`overlap_crops` marks them with ``n_new_lines: None`` and then keeps every line
on screen. This module says what each one most likely was:

    "lost"     — both windows full and nothing in common. The chat turned over
                 completely, so lines in between may never have been seen.
    "cleared"  — a window was not full: cleared, covered, or just opened.
    "repeated" — most lines are in both frames after all, usually because
                 something covered part of the window. They are read twice.
    "unknown"  — a frame's image is no longer on disk.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np

from tibiai import paths
from tibiai.pipeline.overlap_crops import GLYPH_HEIGHT

REGIONS = ("server_log", "local_chat")

# Two lines are the same when this share of their lit pixels coincide.
SAME_LINE = 0.95
# Unrelated frames share up to a fifth of their lines by chance ("You gained 22
# mana."); frames that really overlap shared 60% or more on every hunt checked.
MIN_SHARED_LINES = 3
MIN_SHARED_PART = 0.6


def _lines(bw: np.ndarray, line_ys: list[int]) -> np.ndarray:
    """Return one flat row of 0/1 pixels per text line."""
    bw = np.pad(bw, ((0, GLYPH_HEIGHT), (0, 0)))
    return np.stack([bw[y : y + GLYPH_HEIGHT].ravel() > 128 for y in line_ys]).astype(np.float32)


def compare(before: np.ndarray, after: np.ndarray, line_ys: list[int]) -> tuple[str, list[int]]:
    """Return the kind of skip, and which lines of `after` were already in `before`."""
    a, b = _lines(before, line_ys), _lines(after, line_ys)
    lit_a, lit_b = a.any(axis=1), b.any(axis=1)
    both = a @ b.T
    either = a.sum(axis=1)[:, None] + b.sum(axis=1)[None] - both
    same = both > SAME_LINE * np.maximum(either, 1)

    # Scrolling by s moves line i + s of `before` to line i of `after`.
    n = len(line_ys)
    scroll = max(range(n), key=lambda s: np.count_nonzero(np.diagonal(same[s:])))
    shared = np.flatnonzero(np.diagonal(same[scroll:]))
    comparable = np.count_nonzero(lit_a[scroll:] & lit_b[: n - scroll])
    if len(shared) >= MIN_SHARED_LINES and len(shared) >= MIN_SHARED_PART * comparable:
        return "repeated", shared.tolist()
    return ("lost" if lit_a.all() and lit_b.all() else "cleared"), []


def _region_skips(stem: str, region: str) -> dict | None:
    video_dir = paths.output_dir(stem)
    frames_dir = video_dir / f"_frames_{region}"
    manifest_path = video_dir / f"_crops_{region}" / "_manifest.json"
    linemap_path = frames_dir / "linemap.json"
    if not manifest_path.exists() or not linemap_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text())
    linemap = json.loads(linemap_path.read_text())
    line_ys = linemap["line_ys"]

    def frame(entry: dict) -> tuple[dict, np.ndarray | None]:
        path = frames_dir / f"{entry['frame_number']:06d}.png"
        bw = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE) if path.exists() else None
        return {
            "frame": entry["frame_number"],
            "timestamp": entry["timestamp"],
            "lines": [] if bw is None else np.flatnonzero(_lines(bw, line_ys).any(axis=1)).tolist(),
            "image_url": f"/api/output/{quote(stem)}/{frames_dir.name}/{path.name}",
        }, bw

    skips = []
    # The first entry has nothing before it, so it is not a skip.
    for prev, entry in zip(manifest, manifest[1:], strict=False):
        if entry["n_new_lines"] is not None:
            continue
        (before, bw_before), (after, bw_after) = frame(prev), frame(entry)
        kind, repeated = ("unknown", []) if bw_before is None or bw_after is None \
            else compare(bw_before, bw_after, line_ys)
        skips.append({"kind": kind, "before": before, "after": after, "repeated": repeated})
    return {"region": region, "frames": len(manifest), "line_ys": line_ys,
            "width": linemap["crop_width"], "height": linemap["crop_height"], "skips": skips}


def build(video: str) -> list[dict]:
    """Return every cropped region's full skips. Empty until the crops exist."""
    return [r for region in REGIONS if (r := _region_skips(Path(video).stem, region))]
