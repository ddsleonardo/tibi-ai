"""
Sequential video decoding that only does the work a scan needs.

`cv2.VideoCapture` converts every frame to BGR and hides the graphics card's
decoder. A scan looks at brightness on every frame and at colour on few, so
this reads the decoder's own planes and converts on request. Pixels and frame
numbers are the same as OpenCV's, whichever decoder produced them.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator

import av
import numpy as np
from av.codec.hwaccel import HWAccel


class Frame:
    """One decoded frame. Planes are read on demand; nothing is converted early."""

    def __init__(self, number: int, raw: av.VideoFrame):
        self.number = number
        self._raw   = raw
        self._bgr: np.ndarray | None = None

    def luma(self) -> np.ndarray:
        """Brightness at full resolution, straight from the decoder."""
        plane = self._raw.planes[0]
        rows  = np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)
        return rows[: self._raw.height, : self._raw.width]

    def bgr(self) -> np.ndarray:
        """The frame as `cv2.VideoCapture.read()` would return it."""
        if self._bgr is None:
            raw = self._raw
            if raw.format.name == "nv12":
                # The graphics card interleaves the colour planes. Splitting them
                # is lossless; converting straight from NV12 rounds differently.
                raw = raw.reformat(format="yuv420p")
            self._bgr = raw.to_ndarray(format="bgr24", interpolation="BICUBIC")
        return self._bgr


def read_frames(path: str, start: int = 0, *, gpu: bool = False,
                threads: int = 0) -> Iterator[Frame]:
    """Yield frames from number `start` on. `threads` 0 lets FFmpeg choose."""
    hwaccel = HWAccel("cuda", allow_software_fallback=False) if gpu else None
    with av.open(path, hwaccel=hwaccel) as container:
        stream = container.streams.video[0]
        if not gpu:
            stream.codec_context.thread_count = threads
            stream.codec_context.thread_type = "AUTO"
        origin = stream.start_time or 0
        per_s  = float(stream.average_rate)
        base   = float(stream.time_base)
        if start > 0:
            # Lands on the keyframe at or before `start`; the rest is skipped below.
            container.seek(origin + int(start / per_s / base), stream=stream)
        for raw in container.decode(stream):
            number = int((raw.pts - origin) * base * per_s + 0.5)
            if number >= start:
                yield Frame(number, raw)


def gpu_can_decode(path: str) -> bool:
    """Whether this machine's graphics card can decode this video.

    Tried in a process of its own: without a usable card PyAV does not raise,
    it aborts the interpreter.
    """
    try:
        probe = subprocess.run([sys.executable, "-m", "tibiai.core.video", path],
                               capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False
    return probe.returncode == 0


if __name__ == "__main__":
    next(read_frames(sys.argv[1], gpu=True)).luma()
