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
import os
import shlex
import signal
import sys
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .videos_meta import REPO_ROOT, VIDEOS_DIR

# Maps step name → CLI script name at repo root. Steps that need extra args
# can extend `extra_args` below.
_STEP_SCRIPT: dict[str, str] = {
    "calibrate":         "calibrate.py",
    "frame_harvest":     "frame_harvesting.py",
    "overlap_crops":     "overlap_crops.py",
    "learn_word_glyphs": "learn_word_glyphs.py",
    "ocr_sample":        "ocr_sample.py",
    "run_ocr":           "run_ocr.py",
    "postprocess":       "postprocess.py",
    "damage_summary":    "damage_summary.py",
    "loot_summary":      "loot_summary.py",
    "proficiency":       "extract_proficiency.py",
}

# Some scripts take additional flags beyond the video path. Empty list = none.
_STEP_EXTRA_ARGS: dict[str, list[str]] = {
    "calibrate":         ["--no-browser"],
    "learn_word_glyphs": ["--non-interactive"],
    "postprocess":       ["--non-interactive"],
    "damage_summary":    ["--non-interactive"],
}

LOG_BUFFER_LINES = 5000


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
            "log":        lines,
        }


# In-memory registry. Lost on backend restart by design — the marker-file
# detection means restarting only loses the live log, not the output.
_tasks: dict[str, Task] = {}
# Index of currently-running tasks by (video, step) so we don't double-run.
_running_by_key: dict[tuple[str, str], str] = {}


def known_steps() -> Iterable[str]:
    return _STEP_SCRIPT.keys()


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
    if step not in _STEP_SCRIPT:
        raise ValueError(f"unknown step: {step}")

    if (existing := _running_by_key.get((video, step))) is not None:
        return _tasks[existing]

    script = REPO_ROOT / _STEP_SCRIPT[step]
    if not script.exists():
        raise FileNotFoundError(f"script missing: {script}")

    video_path = VIDEOS_DIR / video
    if not video_path.exists():
        raise FileNotFoundError(f"video not on disk: {video_path}")

    step_args = extra_args if extra_args is not None else _STEP_EXTRA_ARGS.get(step, [])
    cmd = [
        sys.executable,
        str(script),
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
    except asyncio.TimeoutError:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    return True
