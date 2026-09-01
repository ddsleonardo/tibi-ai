"""Path resolution — the thing that used to depend on the working directory."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

from tibiai import paths


def test_assets_resolve_regardless_of_cwd(tmp_path):
    """Importing from an unrelated directory must still find the templates.

    This is the regression the old `Path("font_template/glyphs")` constants
    could not survive: every stage only worked when launched from the repo root.
    """
    code = (
        "from tibiai import paths;"
        "print(paths.GLYPH_META.exists(), paths.ITEMS_JSON.exists(), paths.REPO_ROOT)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path, capture_output=True, text=True, check=True,
    ).stdout.split()
    assert out[0] == "True" and out[1] == "True"
    assert Path(out[2]) == paths.REPO_ROOT


def test_font_and_data_assets_are_present():
    assert paths.GLYPH_DIR.is_dir()
    assert paths.GLYPH_META.is_file()
    assert paths.WORDS_META.is_file()
    for catalogue in (paths.ITEMS_JSON, paths.CREATURES_JSON,
                      paths.SPELLS_JSON, paths.HUNTING_PLACES_JSON):
        assert catalogue.is_file(), f"missing reference data: {catalogue.name}"


def test_output_dir_accepts_a_path_a_filename_or_a_stem():
    expected = paths.OUTPUT_ROOT / "hunt"
    assert paths.output_dir("videos/hunt.mp4") == expected
    assert paths.output_dir("hunt.mp4") == expected
    assert paths.output_dir("hunt") == expected
    assert paths.output_dir(Path("/elsewhere/hunt.mkv")) == expected


def test_calibration_path_sits_under_the_video_output():
    assert paths.calibration_path("hunt.mp4") == (
        paths.OUTPUT_ROOT / "hunt" / "_calibration" / "calibration.json"
    )


def test_data_roots_follow_their_environment_overrides(tmp_path, monkeypatch):
    """Relocating the roots is how this runs anywhere but a source checkout."""
    monkeypatch.setenv("TIBIAI_OUTPUT_DIR", str(tmp_path / "results"))
    monkeypatch.setenv("TIBIAI_VIDEOS_DIR", str(tmp_path / "footage"))
    monkeypatch.setenv("TIBIAI_DATA_DIR", str(tmp_path / "catalogues"))
    for p in ("results", "footage", "catalogues"):
        (tmp_path / p).mkdir()

    reloaded = importlib.reload(paths)
    try:
        assert reloaded.OUTPUT_ROOT == (tmp_path / "results").resolve()
        assert reloaded.VIDEOS_DIR == (tmp_path / "footage").resolve()
        assert reloaded.ITEMS_JSON == (tmp_path / "catalogues").resolve() / "items.json"
        assert reloaded.DB_PATH == (tmp_path / "results").resolve() / "tibiai.db"
        # Font templates ship with the code, so they never move.
        assert reloaded.FONT_DIR == reloaded.REPO_ROOT / "font_template"
    finally:
        for var in ("TIBIAI_OUTPUT_DIR", "TIBIAI_VIDEOS_DIR", "TIBIAI_DATA_DIR"):
            os.environ.pop(var, None)
        importlib.reload(paths)
