"""The web UI's watcher for new recordings."""

from __future__ import annotations

import asyncio
import contextlib

import pytest

from tibiai import paths
from tibiai.webui import auto_calibrate, videos_meta


@pytest.fixture
def watched(tmp_path, monkeypatch):
    """Run the watcher over a throwaway videos/ and return what it calibrated."""
    videos = tmp_path / "videos"
    videos.mkdir()
    monkeypatch.setattr(videos_meta, "VIDEOS_DIR", videos)
    monkeypatch.setattr(paths, "OUTPUT_ROOT", tmp_path / "output")
    monkeypatch.setattr(auto_calibrate, "POLL_SECONDS", 0.01)
    calls: list[str] = []

    async def fake_calibrate(name: str) -> None:
        calls.append(name)

    monkeypatch.setattr(auto_calibrate, "_calibrate", fake_calibrate)

    def _run(while_watching=lambda: None) -> list[str]:
        async def go():
            task = asyncio.create_task(auto_calibrate.watch())
            for _ in range(20):
                while_watching()
                await asyncio.sleep(0.01)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        asyncio.run(go())
        return calls

    return videos, _run


def test_only_uncalibrated_videos_are_calibrated_and_only_once(watched):
    videos, run = watched
    (videos / "new.mp4").write_bytes(b"x")
    (videos / "done.mp4").write_bytes(b"x")
    cal = paths.calibration_path("done.mp4")
    cal.parent.mkdir(parents=True)
    cal.touch()
    # "new" never gains a calibration here, so a retry would show up twice.
    assert run() == ["new.mp4"]


def test_a_recording_in_progress_is_left_alone(watched):
    videos, run = watched
    video = videos / "recording.mp4"

    def record():
        with video.open("ab") as f:
            f.write(b"x")

    assert run(record) == []
    assert run() == ["recording.mp4"]
