"""
Subprocess task runner for pipeline steps.

A "task" is a single execution of one pipeline step on one video. Tasks
are spawned via asyncio.create_subprocess_exec, their stdout (merged with
stderr) is captured into an in-memory bounded buffer, and the live state
is exposed for SSE / polling.

Phase 1 scope:
- Spawn + track tasks, capture stdout, expose status snapshots.
- Cancel a running task (SIGTERM, then SIGKILL after 5s).
- One running task per (video, step) at a time. Re-running while one is
  in progress returns the existing task_id.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shlex
import signal
import sys
import time
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field

from tibiai.paths import REPO_ROOT, VIDEOS_DIR

logger = logging.getLogger("uvicorn.error")

# Maps step name → the module run as `python -m <module>`. Running modules
# rather than file paths keeps the subprocess on the installed package, so it
# resolves imports the same way the backend does.
_STEP_MODULE: dict[str, str] = {
    "calibrate":         "tibiai.pipeline.calibrate",
    "frame_harvest":     "tibiai.pipeline.frame_harvesting",
    "overlap_crops":     "tibiai.pipeline.overlap_crops",
    "ocr_sample":        "tibiai.tools.ocr_sample",
    "run_ocr":           "tibiai.pipeline.run_ocr",
    "postprocess":       "tibiai.pipeline.postprocess",
    "damage_summary":    "tibiai.pipeline.damage_summary",
    "loot_summary":      "tibiai.pipeline.loot_summary",
    "proficiency":       "tibiai.pipeline.extract_proficiency",
    "equipment":         "tibiai.pipeline.extract_equipment",
}

# Some scripts take additional flags beyond the video path. Empty list = none.
_STEP_EXTRA_ARGS: dict[str, list[str]] = {
    "calibrate":         ["--no-browser"],
    "postprocess":       ["--non-interactive"],
    "damage_summary":    ["--non-interactive"],
}

# When the first step succeeds, the second starts by itself.
_FOLLOW_UP: dict[str, str] = {"run_ocr": "postprocess"}

LOG_BUFFER_LINES = 5000

# A progress bar line. The ETA comes last, so a half-read line never matches.
_PROGRESS_RE = re.compile(r"\]\s+(\d+)%.*ETA (\d+):(\d\d)")


def parse_progress(line: str) -> dict | None:
    """Read percent and seconds left off a progress bar, or None if it is not one."""
    m = _PROGRESS_RE.search(line)
    return {"percent": int(m[1]), "eta_s": int(m[2]) * 60 + int(m[3])} if m else None


@dataclass
class Task:
    task_id: str
    video:   str
    step:    str
    cmd:     list[str]
    started_at: float = field(default_factory=time.time)
    ended_at:   float | None = None
    returncode: int | None  = None
    log_lines:  deque[str]  = field(default_factory=lambda: deque(maxlen=LOG_BUFFER_LINES))
    process:    asyncio.subprocess.Process | None = None
    line_event: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled:  bool = False
    progress:   dict | None = None   # latest parse_progress() result

    @property
    def status(self) -> str:
        if self.returncode is None:
            return "running"
        if self.cancelled:
            return "cancelled"
        return "done" if self.returncode == 0 else "failed"

    def snapshot(self, tail_lines: int | None = None) -> dict:
        if tail_lines is None:
            lines = list(self.log_lines)
        else:
            lines = list(self.log_lines)[-tail_lines:]
        return {
            "task_id":    self.task_id,
            "video":      self.video,
            "step":       self.step,
            "cmd":        " ".join(shlex.quote(c) for c in self.cmd),
            "status":     self.status,
            "started_at": self.started_at,
            "ended_at":   self.ended_at,
            "returncode": self.returncode,
            "progress":   self.progress,
            "log":        lines,
        }


# In-memory registry. Lost on backend restart by design — the marker-file
# detection means restarting only loses the live log, not the output.
_tasks: dict[str, Task] = {}
# Index of currently-running tasks by (video, step) so we don't double-run.
_running_by_key: dict[tuple[str, str], str] = {}


def known_steps() -> Iterable[str]:
    return _STEP_MODULE.keys()


def get_task(task_id: str) -> Task | None:
    return _tasks.get(task_id)


def list_tasks(video: str | None = None) -> list[dict]:
    out = []
    for t in _tasks.values():
        if video is not None and t.video != video:
            continue
        out.append(t.snapshot(tail_lines=0))
    return sorted(out, key=lambda d: d["started_at"], reverse=True)


def running_task_id(video: str, step: str) -> str | None:
    return _running_by_key.get((video, step))


async def start_task(video: str, step: str, extra_args: list[str] | None = None) -> Task:
    """Spawn the script for `step` on `video`. Returns the Task immediately;
    the subprocess runs in the background and pumps stdout into the buffer.

    If a task for this (video, step) is already running, returns it instead
    of starting a duplicate.

    `extra_args` overrides _STEP_EXTRA_ARGS for this call only.
    """
    if step not in _STEP_MODULE:
        raise ValueError(f"unknown step: {step}")

    if (existing := _running_by_key.get((video, step))) is not None:
        return _tasks[existing]

    video_path = VIDEOS_DIR / video
    if not video_path.exists():
        raise FileNotFoundError(f"video not on disk: {video_path}")

    step_args = extra_args if extra_args is not None else _STEP_EXTRA_ARGS.get(step, [])
    cmd = [
        sys.executable,
        "-m",
        _STEP_MODULE[step],
        str(video_path),
        *step_args,
    ]

    task_id = uuid.uuid4().hex[:12]
    task = Task(task_id=task_id, video=video, step=step, cmd=cmd)
    _tasks[task_id] = task
    _running_by_key[(video, step)] = task_id

    # Spawn the subprocess in its own process group so cancel() can signal
    # the whole tree (children of e.g. ProcessPoolExecutor in run_ocr).
    # PYTHONUNBUFFERED=1 forces line-buffered stdout so log lines appear
    # immediately instead of waiting for an 8KB block to fill.
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(REPO_ROOT),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
        env=env,
    )
    task.process = proc

    # Background reader: pump stdout lines into the buffer until EOF.
    asyncio.create_task(_pump_output(task))

    return task


async def _pump_output(task: Task) -> None:
    """Read stdout, handling \\r (carriage-return) progress lines.

    \\r overwrites the last log entry in place; \\n appends a new one.
    This way progress bars that rewrite the same terminal line are shown
    as a single updating entry rather than a flood of duplicate lines.
    """
    assert task.process is not None
    proc = task.process
    assert proc.stdout is not None
    cur = ""        # text accumulated since last separator
    cr_mode = False # True when the last separator was \\r (overwrite mode)
    try:
        while True:
            data = await proc.stdout.read(512)
            if not data:
                break
            changed = False
            for ch in data.decode("utf-8", errors="replace"):
                if ch == "\r":
                    if cur:
                        if cr_mode and task.log_lines:
                            task.log_lines[-1] = cur
                        else:
                            task.log_lines.append(cur)
                        cur = ""
                        changed = True
                    cr_mode = True
                elif ch == "\n":
                    if cr_mode and task.log_lines:
                        task.log_lines[-1] = cur
                    else:
                        task.log_lines.append(cur)
                    cur = ""
                    cr_mode = False
                    changed = True
                else:
                    cur += ch
            # Keep the live progress line current between \\r separators
            if cr_mode and cur:
                if task.log_lines:
                    task.log_lines[-1] = cur
                else:
                    task.log_lines.append(cur)
                changed = True
            if changed:
                task.progress = parse_progress(task.log_lines[-1]) or task.progress
                task.line_event.set()
                task.line_event.clear()
    finally:
        if cur:
            if cr_mode and task.log_lines:
                task.log_lines[-1] = cur
            else:
                task.log_lines.append(cur)
        await proc.wait()
        task.returncode = proc.returncode
        task.ended_at = time.time()
        task.line_event.set()
        # Clear from running index so re-runs are allowed.
        _running_by_key.pop((task.video, task.step), None)
    if task.status == "done" and (follow_up := _FOLLOW_UP.get(task.step)):
        try:
            await start_task(task.video, follow_up)
        except OSError as exc:   # the video was moved away meanwhile
            logger.warning("Could not start %s of %s: %s", follow_up, task.video, exc)


async def cancel_task(task_id: str, kill_after: float = 5.0) -> bool:
    """SIGTERM the task's process group, escalate to SIGKILL after kill_after
    seconds if it's still alive. Returns True if a running task was signalled.
    """
    task = _tasks.get(task_id)
    if task is None or task.process is None or task.returncode is not None:
        return False
    task.cancelled = True
    pgid = task.process.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    try:
        await asyncio.wait_for(task.process.wait(), timeout=kill_after)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)
    return True
