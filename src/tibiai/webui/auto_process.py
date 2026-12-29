"""
Take recent recordings as far as the OCR sample while the web UI runs, then
read their Weapon Proficiency window and worn equipment.

Only recordings less than MAX_AGE old are touched (GEAR_MAX_AGE for the
GEAR_STEPS, which need none of the others). Each step is tried once per
backend run, one at a time and newest recording first. A video whose chat
borders cannot be found is left for the user to calibrate by hand, and the
rest runs once they have.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from tibiai.webui import pipeline_state, tasks, videos_meta

logger = logging.getLogger("uvicorn.error")

POLL_SECONDS = 15.0
MAX_AGE = timedelta(days=7)
GEAR_MAX_AGE = timedelta(days=10)

# Steps done without being asked, in order, with their arguments.
STEPS: dict[str, list[str]] = {
    "calibrate":     ["--auto", "--no-browser"],
    "frame_harvest": [],
    "overlap_crops": [],
    "ocr_sample":    [],
    # Last, because a failed step blocks the ones after it.
    "proficiency":   [],
    "equipment":     [],
}
GEAR_STEPS = {"proficiency", "equipment"}

# (size, mtime): tells a finished recording from one still being written.
Signature = tuple[int, int]


def _recent() -> dict[str, Signature]:
    """Return every video young enough for any step, newest first."""
    found = {}
    for name in videos_meta.discover_videos():
        recorded = videos_meta.recorded_at(name)
        if datetime.now() - recorded < max(MAX_AGE, GEAR_MAX_AGE):
            stat = (videos_meta.VIDEOS_DIR / name).stat()
            found[name] = (recorded, (stat.st_size, stat.st_mtime_ns))
    return {n: sig for n, (_, sig) in sorted(found.items(), key=lambda kv: kv[1][0], reverse=True)}


def _next_step(name: str) -> str | None:
    """Return the first step still to do, or None if done or already running."""
    if any(tasks.running_task_id(name, step) for step in STEPS):
        return None
    age = datetime.now() - videos_meta.recorded_at(name)
    return next((s for s in STEPS
                 if age < (GEAR_MAX_AGE if s in GEAR_STEPS else MAX_AGE)
                 and pipeline_state.step_status(name, s) != "done"), None)


async def _run(name: str, step: str) -> None:
    task = await tasks.start_task(name, step, extra_args=STEPS[step])
    try:
        while task.returncode is None:
            await asyncio.sleep(0.5)
    finally:
        # Still running only if the backend is shutting down.
        if task.returncode is None:
            await tasks.cancel_task(task.task_id)
    logger.info("Automatic %s of %s: %s", step, name, task.status)


async def watch() -> None:
    """Poll videos/ forever, processing whatever is recent and not done."""
    seen:  dict[str, Signature] = {}
    tried: set[tuple[str, str, Signature]] = set()
    while True:
        try:
            recent = _recent()
            # Unchanged since the previous poll, so nothing is still writing it.
            ready = [(n, step, sig) for n, sig in recent.items()
                     if seen.get(n) == sig and (step := _next_step(n))
                     and (n, step, sig) not in tried]
            seen = recent
            if ready:
                tried.add(ready[0])
                await _run(*ready[0][:2])
                continue
        except OSError as exc:   # a file vanished mid-poll
            logger.warning("Automatic processing: %s", exc)
        await asyncio.sleep(POLL_SECONDS)
