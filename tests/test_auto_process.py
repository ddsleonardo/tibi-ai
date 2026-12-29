"""The web UI's watcher for recent recordings."""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from datetime import datetime, timedelta

import pytest

from tibiai.webui import auto_process, pipeline_state, videos_meta


def _finish(output, name: str, step: str) -> None:
    for marker in pipeline_state._STEP_MARKERS[step]:
        path = output / name.removesuffix(".mp4") / marker
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


@pytest.fixture
def watched(tmp_path, monkeypatch):
    """Run the watcher over a throwaway videos/ and return the steps it ran."""
    videos, output = tmp_path / "videos", tmp_path / "output"
    videos.mkdir()
    monkeypatch.setattr(videos_meta, "VIDEOS_DIR", videos)
    monkeypatch.setattr(pipeline_state, "OUTPUT_ROOT", output)
    monkeypatch.setattr(auto_process, "POLL_SECONDS", 0.01)

    def _run(while_watching=lambda: None, succeed=True) -> list[tuple[str, str]]:
        calls: list[tuple[str, str]] = []

        async def fake_run(name: str, step: str) -> None:
            calls.append((name, step))
            if succeed:
                _finish(output, name, step)

        monkeypatch.setattr(auto_process, "_run", fake_run)

        async def go():
            task = asyncio.create_task(auto_process.watch())
            for _ in range(20):
                while_watching()
                await asyncio.sleep(0.01)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        asyncio.run(go())
        return calls

    return videos, output, _run


def test_runs_only_the_missing_steps_in_order(watched):
    videos, output, run = watched
    for name in ("new.mp4", "calibrated.mp4", "done.mp4"):
        (videos / name).write_bytes(b"x")
    _finish(output, "calibrated.mp4", "calibrate")
    steps = ["calibrate", "frame_harvest", "overlap_crops", "ocr_sample", "proficiency", "equipment"]
    for step in steps:
        _finish(output, "done.mp4", step)
    calls = run()
    assert [s for n, s in calls if n == "new.mp4"] == steps
    assert [s for n, s in calls if n == "calibrated.mp4"] == steps[1:]
    assert not [s for n, s in calls if n == "done.mp4"]


def test_a_failed_step_is_not_retried_and_blocks_the_next(watched):
    videos, _, run = watched
    (videos / "new.mp4").write_bytes(b"x")
    assert run(succeed=False) == [("new.mp4", "calibrate")]


def test_older_recordings_get_the_gear_only_then_nothing(watched):
    videos, _, run = watched

    def named(days: float) -> str:
        return f"{datetime.now() - timedelta(days=days):%Y-%m-%d_%H-%M-%S}.mp4"

    # The date in the name wins: a copied file gets a fresh mtime.
    recent, older = named(6.9), named(9.9)
    for name in (recent, older, named(10.1)):
        (videos / name).write_bytes(b"x")
    undated = videos / "undated.mp4"
    undated.write_bytes(b"x")
    long_ago = time.time() - 10.1 * 86400
    os.utime(undated, (long_ago, long_ago))
    assert run() == [*((recent, step) for step in auto_process.STEPS), (older, "proficiency"), (older, "equipment")]


def test_a_recording_in_progress_is_left_alone(watched):
    videos, _, run = watched
    video = videos / "recording.mp4"

    def record():
        with video.open("ab") as f:
            f.write(b"x")

    assert run(record) == []
    assert run()[0] == ("recording.mp4", "calibrate")
