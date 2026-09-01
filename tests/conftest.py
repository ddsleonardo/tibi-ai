"""Shared fixtures. Nothing here touches a video file or the network."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from tibiai import paths
from tibiai.core import ocr

GLYPH_HEIGHT = 11


@pytest.fixture(scope="session")
def glyph_meta() -> dict:
    return json.loads(paths.GLYPH_META.read_text())


@pytest.fixture(scope="session")
def char_glyphs() -> list[tuple[str, np.ndarray]]:
    return ocr.prepare_glyphs()


@pytest.fixture(scope="session")
def word_glyphs() -> list[tuple[str, np.ndarray, int, int]]:
    return ocr.load_word_glyphs()


@pytest.fixture(scope="session")
def render_line(glyph_meta):
    """Draw text the way the game does: glyph bitmaps on a 13px stride.

    Composing lines out of the same templates the matcher uses gives us a
    ground truth to OCR back, so the engine can be exercised without a video.
    """
    def _render(text: str, gap: int = 2, space: int = 4) -> np.ndarray:
        cols = [np.zeros((GLYPH_HEIGHT, 2), np.uint8)]
        for ch in text:
            if ch == " ":
                cols.append(np.zeros((GLYPH_HEIGHT, space), np.uint8))
                continue
            info = glyph_meta[ch]
            img = cv2.imread(str(paths.FONT_DIR / info["file"]), cv2.IMREAD_GRAYSCALE)
            assert img is not None, f"missing glyph template for {ch!r}"
            cols.append(img)
            cols.append(np.zeros((GLYPH_HEIGHT, gap), np.uint8))
        return np.hstack(cols)

    return _render
