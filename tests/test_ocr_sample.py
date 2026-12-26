"""Changing word glyphs from the OCR sample, without a video."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from tibiai import paths
from tibiai.core import ocr
from tibiai.tools import ocr_sample
from tibiai.webui import main as webui_main
from tibiai.webui import videos_meta

LINE = "01:02:33 A demon loses 428 hitpoints"
URL = "/api/videos/hunt.mp4"


@pytest.fixture
def sampled(tmp_path, monkeypatch, render_line):
    """A client over one sampled frame holding LINE, and its own word glyphs."""
    font, videos, output = tmp_path / "font", tmp_path / "videos", tmp_path / "output"
    for d in (font / "words", videos, output / "hunt" / "_calibration", output / "hunt" / "_ocr_sample"):
        d.mkdir(parents=True)
    (videos / "hunt.mp4").touch()
    meta = font / "words.json"
    cv2.imwrite(str(font / "words" / "demon.png"), render_line("demon")[:, 2:-1])
    meta.write_text(json.dumps({"demon": {"file": "words/demon.png", "left_pad": 1, "right_pad": 1}}))

    monkeypatch.setattr(videos_meta, "VIDEOS_DIR", videos)
    monkeypatch.setattr(videos_meta, "META_PATH", tmp_path / "videos.json")
    monkeypatch.setattr(paths, "OUTPUT_ROOT", output)
    monkeypatch.setattr(webui_main, "OUTPUT_ROOT", output)
    monkeypatch.setattr(webui_main, "_WORDS_META", meta)
    monkeypatch.setattr(webui_main, "_FONT_WORDS_DIR", font / "words")
    load = ocr.load_word_glyphs
    monkeypatch.setattr(ocr, "load_word_glyphs", lambda: load(meta))

    strip = np.pad(render_line(LINE), ((1, 1), (0, 40)))
    h, w = strip.shape
    hunt = output / "hunt"
    (hunt / "_calibration" / "calibration.json").write_text(json.dumps(
        {"server_log": {"x": 0, "y": 0, "w": w, "h": h, "line_start_phase": 1}}))
    cv2.imwrite(str(hunt / "_calibration" / "bg_server_log.png"), np.zeros((h, w, 3), np.uint8))
    cv2.imwrite(str(hunt / "_ocr_sample" / "00_frame.png"), cv2.cvtColor(strip, cv2.COLOR_GRAY2BGR))
    (hunt / "_ocr_sample" / "results.json").write_text(json.dumps(
        [{"frame_no": 7, "video_timestamp": "", "lines": [], "frame_image": "00_frame.png", "warnings": []}]))
    return TestClient(webui_main.app), meta


def _read(client) -> tuple[dict, dict[str, dict]]:
    response = client.post(f"{URL}/ocr-sample/reread")
    assert response.status_code == 200, response.text
    line = response.json()[0]["lines"][0]
    assert line["text"] == LINE
    return line, {s["text"]: s for s in line["segments"]}


def test_a_disabled_word_glyph_is_left_out_of_the_next_read(sampled):
    client, _ = sampled
    assert _read(client)[1]["demon"]["glyph"] == "word"
    client.put(f"{URL}/ocr-glyph-blacklist", json={"blacklisted": ["demon"]})
    assert _read(client)[1]["demon"]["glyph"] == "char"
    client.put(f"{URL}/ocr-glyph-blacklist", json={"blacklisted": []})
    assert _read(client)[1]["demon"]["glyph"] == "word"


def test_part_of_a_line_becomes_a_word_glyph(sampled):
    client, _ = sampled
    line, segments = _read(client)
    body = {"phrase": "428 hitpoints", "frame_no": 7, "y": line["y"],
            "x_start": segments["428"]["x_start"], "x_end": segments["hitpoints"]["x_end"]}
    assert client.post(f"{URL}/word-glyphs", json=body).status_code == 200
    assert _read(client)[1]["428 hitpoints"]["glyph"] == "word"
    assert client.post(f"{URL}/word-glyphs", json=body).status_code == 409   # exists now


def test_bad_selections_are_refused(sampled):
    client, meta = sampled
    y = _read(client)[0]["y"]
    before = meta.read_text()
    blank = {"phrase": "ghost", "frame_no": 7, "y": y, "x_start": 5000, "x_end": 5010}
    assert client.post(f"{URL}/word-glyphs", json=blank).status_code == 409
    assert client.post(f"{URL}/word-glyphs", json=blank | {"phrase": "  "}).status_code == 400
    assert client.post(f"{URL}/word-glyphs", json=blank | {"frame_no": 8}).status_code == 409
    assert meta.read_text() == before


def test_phrases_that_differ_by_punctuation_keep_separate_images(sampled):
    client, meta = sampled
    line, segments = _read(client)
    body = {"phrase": "(demon", "frame_no": 7, "y": line["y"],
            "x_start": segments["demon"]["x_start"], "x_end": segments["demon"]["x_end"]}
    assert client.post(f"{URL}/word-glyphs", json=body).status_code == 200
    files = {info["file"] for info in json.loads(meta.read_text()).values()}
    assert files == {"words/demon.png", "words/demon_2.png"}


def test_a_sample_from_before_recalibrating_is_refused(sampled):
    client, _ = sampled
    cal = paths.calibration_path("hunt.mp4")
    region = json.loads(cal.read_text())
    region["server_log"]["w"] -= 1
    cal.write_text(json.dumps(region))
    response = client.post(f"{URL}/ocr-sample/reread")
    assert response.status_code == 409
    assert "re-calibrated" in response.json()["detail"]
    assert ocr_sample._load_results("hunt")[0]["lines"] == []


def test_random_frames_differ_and_stay_inside_the_video():
    even = ocr_sample._pick_frames(10_000, 30.0, 5, random_frames=False)
    assert even == ocr_sample._pick_frames(10_000, 30.0, 5, random_frames=False)
    picks = [ocr_sample._pick_frames(10_000, 30.0, 5, random_frames=True) for _ in range(20)]
    assert len({tuple(p) for p in picks}) > 1
    for p in picks:
        assert p == sorted(set(p)) and len(p) == 5
        assert p[0] >= 60 and p[-1] < 9_940
    assert len(ocr_sample._pick_frames(3, 30.0, 5, random_frames=True)) == 1   # tiny clip


def test_a_word_glyph_that_disagrees_with_the_letters_is_flagged(render_line, char_glyphs):
    """Regression: "tree" matched "true" closely enough to win, unnoticed."""
    def flagged(glyph: str, line: str) -> list[tuple[str, str, str]]:
        image = np.pad(render_line(glyph)[:, 2:-1].astype(np.float32) / 255, ((0, 0), (1, 1)))
        strip = np.pad(render_line(line), ((0, 0), (0, 40)))
        tokens = ocr.ocr_line_tokens(strip, char_glyphs, [(glyph, image, 1, 1)])
        segments = ocr_sample._segments(tokens, ocr.ocr_line_tokens(strip, char_glyphs))
        return [(s["text"], s["letters"], s["whole_word"][2]) for s in segments if "letters" in s]

    assert flagged("tree", "01:02:33 A true asura") == [("tree", "true", "true")]
    assert flagged("tree", "01:02:33 A tree asura") == []
    # The fix is a glyph for the whole word, without the comma.
    assert flagged("blue", "01:02:33 A flask of demonic blood, a coin") == [("blue", "bloo", "blood")]
