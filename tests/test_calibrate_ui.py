"""The calibration page's confirm handshake.

`run_browser_ui` serves the page, waits for a confirm, then runs the caller's
post-calibration work *while still serving*, so the page can poll `/status`
and find out when it is finished. These drive that server over HTTP the way
the page does — no browser, and nothing beyond localhost.
"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import numpy as np
import pytest

from tibiai.pipeline import calibrate

REGIONS = {
    "local_chat": {"x": 100, "y": 300, "w": 180, "h": 250},
    "server_log": {"x": 300, "y": 300, "w": 380, "h": 250},
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(port: int, path: str, timeout: float = 5):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return r.read()


def _await_phase(port: int, *phases: str, timeout: float = 10.0) -> dict:
    """Poll /status until it reports one of `phases`, as the page does.

    A refused connection means the server is still binding, so it is retried
    like any other not-yet answer rather than failing the test.
    """
    deadline = time.monotonic() + timeout
    last: object = "never connected"
    while time.monotonic() < deadline:
        try:
            state = json.loads(_get(port, "/status", timeout=2))
        except (urllib.error.URLError, OSError) as exc:
            last = exc
        else:
            last = state
            if state["phase"] in phases:
                return state
        time.sleep(0.05)
    raise AssertionError(f"never reached {phases}; last saw {last!r}")


@pytest.fixture
def server(tmp_path):
    """Run run_browser_ui in a thread; yield a handle to drive it over HTTP."""
    port = _free_port()
    out  = tmp_path / "calibration.json"
    frame = np.zeros((600, 800, 3), np.uint8)

    class Handle:
        def __init__(self):
            self.port   = port
            self.out    = out
            self.error  = None
            self.thread = None

        def confirm(self) -> str:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/save",
                data=json.dumps(REGIONS).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.read().decode()

    h = Handle()

    def run(on_confirm):
        try:
            calibrate.run_browser_ui(
                frame, REGIONS, out, open_browser=False, on_confirm=on_confirm, port=port
            )
        except BaseException as exc:      # re-raised in the test, not swallowed
            h.error = exc

    def start(on_confirm):
        h.thread = threading.Thread(target=run, args=(on_confirm,), daemon=True)
        h.thread.start()
        _await_phase(port, "waiting")     # server is up
        return h

    h.start = start
    yield h
    # Daemon thread, so a test that failed before confirming cannot wedge the
    # suite; the join just gives a healthy run time to unwind.
    if h.thread is not None:
        h.thread.join(timeout=15)


def test_status_walks_waiting_to_working_to_done(server, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def work():
        started.set()
        assert release.wait(10), "test never released the work"

    h = server.start(work)
    assert json.loads(_get(h.port, "/status"))["phase"] == "waiting"

    assert "computing line map" in h.confirm()
    assert started.wait(5)
    # Still serving while the post-calibration work runs — the whole point.
    assert json.loads(_get(h.port, "/status"))["phase"] == "working"

    release.set()
    final = _await_phase(h.port, "done")
    assert "close this tab" in final["message"]
    assert h.error is None
    assert h.out.exists()


def test_failure_reaches_the_page_and_still_reraises(server):
    def boom():
        raise RuntimeError("bg scan blew up")

    h = server.start(boom)
    h.confirm()
    final = _await_phase(h.port, "error")
    assert "bg scan blew up" in final["message"]

    h.thread.join(timeout=15)
    assert isinstance(h.error, RuntimeError)


def test_server_is_closed_once_the_page_has_seen_the_result(server):
    h = server.start(lambda: None)
    h.confirm()
    _await_phase(h.port, "done")          # marks the final state as seen
    h.thread.join(timeout=30)
    assert not h.thread.is_alive(), "run_browser_ui did not return after the page saw 'done'"

    # Shutdown is asynchronous with the join returning, and a loaded machine can
    # leave the listener answering for a moment. Poll rather than demanding the
    # port be shut on the first try — a race here is a flaky test, not a bug.
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            _get(h.port, "/status", timeout=2)
        except (urllib.error.URLError, OSError):
            return
        time.sleep(0.1)
    raise AssertionError("calibration server still answering after it should have closed")


def test_an_abandoned_tab_does_not_strand_the_cli(server, monkeypatch):
    """Nobody polls after confirming; the linger cap has to end the wait."""
    monkeypatch.setattr(calibrate, "_STATUS_LINGER", 0.5)
    h = server.start(lambda: None)
    h.confirm()
    h.thread.join(timeout=15)
    assert not h.thread.is_alive()
    assert h.error is None


def test_finishing_while_status_is_being_answered_still_shows_the_result(server, monkeypatch):
    """A poll answered with "working" must not count as having seen the result."""
    answering = threading.Event()

    def slow_dumps(obj, **kw):
        text = json.dumps(obj, **kw)
        if obj.get("phase") == "working":
            answering.set()
            time.sleep(0.3)               # the work finishes in here
        return text

    monkeypatch.setattr(calibrate, "json", SimpleNamespace(dumps=slow_dumps, loads=json.loads))
    h = server.start(lambda: answering.wait(10))
    h.confirm()
    assert json.loads(_get(h.port, "/status"))["phase"] == "working"
    _await_phase(h.port, "done")
