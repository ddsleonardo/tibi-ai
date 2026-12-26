"""Web UI smoke tests — the routes exist, and they answer over a fake data root."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tibiai.webui import main as webui_main
from tibiai.webui import pipeline_state, videos_meta


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A client backed by a throwaway videos/ and output/ tree."""
    videos = tmp_path / "videos"
    output = tmp_path / "output"
    videos.mkdir()
    output.mkdir()
    (videos / "hunt.mp4").touch()

    monkeypatch.setattr(videos_meta, "VIDEOS_DIR", videos)
    monkeypatch.setattr(videos_meta, "META_PATH", tmp_path / "videos.json")
    monkeypatch.setattr(pipeline_state, "OUTPUT_ROOT", output)
    monkeypatch.setattr(webui_main, "OUTPUT_ROOT", output)
    return TestClient(webui_main.app)


def test_health(client):
    assert client.get("/api/health").json() == {"ok": True}


def test_videos_are_listed_with_per_step_status(client):
    body = client.get("/api/videos").json()
    assert [v["name"] for v in body] == ["hunt.mp4"]
    assert set(body[0]["status"]) == set(pipeline_state.STEP_ORDER)
    assert body[0]["status"]["calibrate"] == "not_started"


def test_unknown_video_is_a_404(client):
    r = client.get("/api/videos/never_recorded.mp4")
    assert r.status_code == 404
    assert "not found" in r.json()["detail"]


def test_tags_round_trip(client):
    r = client.put("/api/videos/hunt.mp4/tags",
                   json={"dungeon": "Iks Yapunac", "level": 457})
    assert r.status_code == 200
    assert client.get("/api/videos/hunt.mp4").json()["level"] == 457


def test_invalid_party_is_a_400(client):
    r = client.put("/api/videos/hunt.mp4/tags", json={"party": "raid"})
    assert r.status_code == 400


def test_tags_on_an_unknown_video_is_a_404(client):
    r = client.put("/api/videos/never_recorded.mp4/tags", json={"level": 1})
    assert r.status_code == 404


def test_unknown_pipeline_step_is_a_400(client):
    r = client.post("/api/videos/hunt.mp4/run/not_a_step")
    assert r.status_code == 400


def test_windows_are_empty_until_calibrated(client):
    assert client.get("/api/videos/hunt.mp4/windows").json() == {"windows": [], "warnings": []}
    assert client.get("/api/videos/never_recorded.mp4/windows").status_code == 404


def test_step_order_matches_the_task_runner(client):
    """The UI's step list and the runner's step table must not drift apart."""
    from tibiai.webui import tasks
    steps = client.get("/api/steps").json()
    assert set(steps) <= set(tasks.known_steps())


def test_videos_carry_file_facts_even_when_unreadable(client):
    media = client.get("/api/videos").json()[0]["media"]
    assert media == {"size_bytes": 0, "duration_s": None, "width": None, "height": None}


def test_level_can_be_cleared_without_touching_the_rest(client):
    client.put("/api/videos/hunt.mp4/tags", json={"level": 457, "party": "duo"})
    r = client.put("/api/videos/hunt.mp4/tags", json={"level": None}).json()
    assert (r["level"], r["party"]) == (None, "duo")


def test_progress_is_read_off_the_harvest_bar():
    from tibiai.pipeline.frame_harvesting import progress_bar
    from tibiai.webui.tasks import parse_progress

    line = progress_bar(450, 0, 1000, 45.0, {"server_log": 12})
    assert parse_progress(line) == {"percent": 45, "eta_s": 55}
    # The pipe can hand over half a line.
    assert parse_progress(line[:-1]) is None
    assert parse_progress("Decoding on the graphics card") is None


def test_only_words_still_to_review_are_offered(client, tmp_path, monkeypatch):
    import json
    import types

    import numpy as np

    from tibiai.tools import learn_word_glyphs

    monkeypatch.setattr(learn_word_glyphs, "output_dir_for", lambda stem: tmp_path / "output" / stem)
    words = tmp_path / "words.json"
    words.write_text(json.dumps({"already learned": {}}))
    monkeypatch.setattr(webui_main, "_WORDS_META", words)
    video = types.SimpleNamespace(stem="hunt")
    found = {p: (0, 20, np.zeros((11, 40), np.uint8)) for p in ("already learned", "brand new")}

    def offered() -> list[str]:
        return [c["phrase"] for c in client.get("/api/videos/hunt.mp4/word-glyphs-candidates").json()]

    learn_word_glyphs._save_candidates_non_interactive(found, video)
    assert offered() == ["brand new"]
    client.post("/api/videos/hunt.mp4/word-glyphs-confirm", json={"approved": []})
    assert offered() == []
    # A new scan asks again, and one that finds nothing clears the last one's words.
    learn_word_glyphs._save_candidates_non_interactive(found, video)
    assert offered() == ["brand new"]
    learn_word_glyphs._save_candidates_non_interactive({}, video)
    assert offered() == []


@pytest.mark.parametrize(("exit_code", "expected"), [(0, ["run_ocr", "postprocess"]), (1, ["run_ocr"])])
def test_parsing_follows_a_successful_read(tmp_path, monkeypatch, exit_code, expected):
    import asyncio

    from tibiai.webui import tasks
    (tmp_path / "hunt.mp4").touch()
    (tmp_path / "fake_step.py").write_text(f"raise SystemExit({exit_code})")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(tasks, "VIDEOS_DIR", tmp_path)
    monkeypatch.setattr(tasks, "_STEP_MODULE", dict.fromkeys(tasks._STEP_MODULE, "fake_step"))
    monkeypatch.setattr(tasks, "_tasks", {})
    monkeypatch.setattr(tasks, "_running_by_key", {})

    async def go():
        await tasks.start_task("hunt.mp4", "run_ocr")
        while tasks._running_by_key:
            await asyncio.sleep(0.02)
    asyncio.run(go())
    assert [t.step for t in tasks._tasks.values()] == expected


def test_reading_again_drops_the_parsed_logs_but_keeps_the_answers(client, tmp_path):
    out = tmp_path / "output" / "hunt"
    out.mkdir()
    for f in ("server_log.json", "local_chat.json", "battle_log.json", "entity_map.json"):
        (out / f).write_text("{}")
    client.post("/api/videos/hunt.mp4/reset/run_ocr")
    assert [p.name for p in out.iterdir()] == ["entity_map.json"]


def test_kill_timeline_answers_before_a_hunt_is_analysed(client, tmp_path, monkeypatch):
    from tibiai.core import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tibiai.db")
    assert client.get("/api/videos/hunt.mp4/kill-timeline").json()["kills"] == []
    assert client.get("/api/videos/never_recorded.mp4/kill-timeline").status_code == 404
    assert client.get("/api/videos/hunt.mp4/taken-instances").json()["ready"] is False
    assert client.get("/api/videos/never_recorded.mp4/taken-instances").status_code == 404
