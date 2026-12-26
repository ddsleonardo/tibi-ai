"""
Calibrate new recordings in the background while the web UI is running.

A video counts as new while it has no calibration. Each is tried once per
backend run, one at a time and newest first. A video whose chat borders cannot
be found is left for the user to calibrate by hand.
"""

from __future__ import annotations

import asyncio
import logging

from tibiai import paths
from tibiai.webui import tasks, videos_meta

logger = logging.getLogger("uvicorn.error")

POLL_SECONDS = 15.0

# (size, mtime): tells a finished recording from one still being written.
Signature = tuple[int, int]


def _uncalibrated() -> dict[str, Signature]:
    """Return every video without a calibration, newest first."""
    found = {}
    for name in videos_meta.discover_videos():
        if not paths.calibration_path(name).exists():
            stat = (videos_meta.VIDEOS_DIR / name).stat()
            found[name] = (stat.st_size, stat.st_mtime_ns)
    return dict(sorted(found.items(), key=lambda kv: -kv[1][1]))


async def _calibrate(name: str) -> None:
    task = await tasks.start_task(name, "calibrate", extra_args=["--auto", "--no-browser"])
    try:
        while task.returncode is None:
            await asyncio.sleep(0.5)
    finally:
        # Still running only if the backend is shutting down.
        if task.returncode is None:
            await tasks.cancel_task(task.task_id)
    logger.info("Auto-calibration of %s: %s", name, task.status)


async def watch() -> None:
    """Poll videos/ forever, calibrating whatever is new."""
    seen:  dict[str, Signature] = {}
    tried: dict[str, Signature] = {}
    while True:
        try:
            pending = _uncalibrated()
            # Unchanged since the previous poll, so nothing is still writing it.
            ready = [n for n, sig in pending.items()
                     if seen.get(n) == sig and tried.get(n) != sig
                     and tasks.running_task_id(n, "calibrate") is None]
            seen = pending
            if ready:
                tried[ready[0]] = pending[ready[0]]
                await _calibrate(ready[0])
                continue
        except OSError as exc:   # a file vanished mid-poll
            logger.warning("Auto-calibration: %s", exc)
        await asyncio.sleep(POLL_SECONDS)
