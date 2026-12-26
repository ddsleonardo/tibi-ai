"""
What the UI shows about a video file itself: its length and size, and a still.

Stills are cached next to the video's results. Seeking to the middle of a 4 GB
recording takes about half a second, and the video list wants one per card.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from tibiai import paths
from tibiai.core.windows import find_game_view
from tibiai.webui import videos_meta

STILL_WIDTH = {"full": 1280, "game": 640}

# A page of cards asks for every still at once; decoding them all in parallel
# would starve a pipeline run.
_decoders = threading.Semaphore(4)


def _cache_dir(name: str) -> Path:
    return paths.output_dir(name) / "_thumbnails"


def _write(path: Path, data: bytes) -> None:
    """Write in one step, so a concurrent request never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}")
    tmp.write_bytes(data)
    tmp.replace(path)


@lru_cache(maxsize=512)
def _probe(path: Path, size: int, mtime_ns: int) -> dict:
    """Read the container, or what was read last time if the file is the same.

    Kept on disk because opening forty recordings takes several seconds, which
    the video list would otherwise pay after every server start.
    """
    saved = _cache_dir(path.name) / "info.json"
    key   = [size, mtime_ns]
    if saved.exists():
        record = json.loads(saved.read_text())
        if record["key"] == key:
            return record["info"]

    info = {"size_bytes": size, "duration_s": None, "width": None, "height": None}
    cap  = cv2.VideoCapture(str(path))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or fps <= 0:
            return info
        info["duration_s"] = round(cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps)
        info["width"]      = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        info["height"]     = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        cap.release()
    _write(saved, json.dumps({"key": key, "info": info}).encode())
    return info


def probe(name: str) -> dict:
    """Return the video's size, duration and resolution (None if unreadable)."""
    path = videos_meta.VIDEOS_DIR / name
    stat = path.stat()
    return _probe(path, stat.st_size, stat.st_mtime_ns)


def probe_all(names: Iterable[str]) -> list[dict]:
    """Probe several videos at once; opening each takes about 0.1s when cold."""
    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(probe, names))


def _crop_to_game(frame: np.ndarray) -> np.ndarray:
    if (view := find_game_view(frame)) is None:
        # Layout not recognised: the part of the screen the game usually fills.
        h, w = frame.shape[:2]
        view = (w * 3 // 10, h // 20, w * 2 // 5, h // 2)
    x, y, w, h = view
    return frame[y : y + h, x : x + w]


def still(name: str, view: str) -> bytes:
    """Return a mid-video JPEG: the "full" frame, or only the "game" world.

    Raises RuntimeError if the video cannot be read.
    """
    video  = videos_meta.VIDEOS_DIR / name
    cached = _cache_dir(name) / f"{view}.jpg"
    with _decoders:
        if cached.exists() and cached.stat().st_mtime >= video.stat().st_mtime:
            return cached.read_bytes()
        cap = cv2.VideoCapture(str(video))
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total // 2))
            ok, frame = cap.read()
        finally:
            cap.release()
        if not ok:
            raise RuntimeError(f"could not read a frame from {name}")
        if view == "game":
            frame = _crop_to_game(frame)
        h, w = frame.shape[:2]
        if w > STILL_WIDTH[view]:
            scale = STILL_WIDTH[view] / w
            frame = cv2.resize(frame, (STILL_WIDTH[view], int(h * scale)),
                               interpolation=cv2.INTER_AREA)
        data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()
        _write(cached, data)
    return data
