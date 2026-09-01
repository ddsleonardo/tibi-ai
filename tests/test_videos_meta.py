"""Video metadata sidecar: validation, and what survives a round trip."""

from __future__ import annotations

import json

import pytest

from tibiai.webui import videos_meta as vm


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Point the sidecar and the video directory at a throwaway tree."""
    videos = tmp_path / "videos"
    videos.mkdir()
    (videos / "hunt.mp4").touch()
    (videos / "notes.txt").touch()
    monkeypatch.setattr(vm, "VIDEOS_DIR", videos)
    monkeypatch.setattr(vm, "META_PATH", tmp_path / "videos.json")
    return tmp_path


def test_discovery_ignores_non_video_files(store):
    assert vm.discover_videos() == ["hunt.mp4"]


def test_update_and_read_back(store):
    vm.update_meta("hunt.mp4", {"dungeon": "Iks Yapunac", "party": "solo", "level": 457})
    got = vm.get_video("hunt.mp4")
    assert got["dungeon"] == "Iks Yapunac"
    assert got["level"] == 457


def test_level_is_coerced_to_int(store):
    assert vm.update_meta("hunt.mp4", {"level": "457"})["level"] == 457


def test_invalid_level_is_rejected(store):
    with pytest.raises(ValueError, match="level"):
        vm.update_meta("hunt.mp4", {"level": "not a number"})


def test_invalid_party_is_rejected(store):
    with pytest.raises(ValueError, match="party"):
        vm.update_meta("hunt.mp4", {"party": "raid"})


def test_tags_must_be_a_list(store):
    with pytest.raises(ValueError, match="tags"):
        vm.update_meta("hunt.mp4", {"tags": "bestiary"})


def test_unknown_video_raises(store):
    with pytest.raises(KeyError):
        vm.update_meta("never_recorded.mp4", {"level": 1})


def test_metadata_survives_a_video_going_missing(store):
    """Deleting the file must not lose its tags — re-adding it restores them."""
    vm.update_meta("hunt.mp4", {"tags": ["bestiary"]})
    (store / "videos" / "hunt.mp4").unlink()

    assert vm.discover_videos() == []
    stored = json.loads((store / "videos.json").read_text())
    assert stored["videos"]["hunt.mp4"]["tags"] == ["bestiary"]

    (store / "videos" / "hunt.mp4").touch()
    assert vm.get_video("hunt.mp4")["tags"] == ["bestiary"]


def test_unset_metadata_reads_back_as_empty_defaults(store):
    got = vm.get_video("hunt.mp4")
    assert got == {"name": "hunt.mp4", "dungeon": "", "party": "",
                   "level": None, "tags": [], "notes": ""}
