"""The OCR engine, exercised on lines rendered from the glyph templates."""

from __future__ import annotations

import numpy as np
import pytest

from tibiai.core import ocr

# Real Server Log lines. Each starts with a timestamp, as every game line does.
SAMPLE_LINES = [
    "00:31:07 You lose 67 mana",
    "01:02:33 A demon loses 428 hitpoints due to your attack",
    "00:04:19 Loot of a dragon: a gold coin",
    "02:15:00 You advanced from Level 456 to Level 457",
]


@pytest.mark.parametrize("line", SAMPLE_LINES)
def test_round_trip(line, render_line, char_glyphs, word_glyphs):
    """Text drawn with the glyph templates reads back character for character."""
    text, first_x = ocr.ocr_line(render_line(line), char_glyphs, word_glyphs)
    assert text.strip() == line
    assert first_x >= 0


def test_round_trip_without_word_glyphs(render_line, char_glyphs):
    """Character matching alone is enough; word glyphs are a speed-up."""
    line = "00:31:07 You lose 67 mana"
    text, _ = ocr.ocr_line(render_line(line), char_glyphs)
    assert text.strip() == line


def test_tokens_say_which_glyphs_read_them(render_line, char_glyphs, word_glyphs):
    """The sample view colours each piece by this, under the pixels it came from."""
    from tibiai.tools.ocr_sample import _segments

    strip = render_line("01:02:33 A demon loses 428 hitpoints")
    letters = ocr.ocr_line_tokens(strip, char_glyphs)
    segments = _segments(ocr.ocr_line_tokens(strip, char_glyphs, word_glyphs), letters)
    kind = {s["text"]: s["glyph"] for s in segments}
    assert kind["01:02:33"] == kind["428"] == "char"
    assert kind["demon"] == kind["loses"] == "word"
    assert not any("letters" in s for s in segments)   # both readings agree
    for before, after in zip(segments, segments[1:], strict=False):
        assert before["x_end"] <= after["x_start"]
    assert {s["glyph"] for s in _segments(letters, letters)} == {"char"}


def test_glyphs_are_eleven_px_tall():
    """The whole engine assumes a fixed 11px glyph height."""
    for char, img in ocr.load_glyphs():
        assert img.shape[0] == ocr.GLYPH_HEIGHT, f"{char!r} is {img.shape[0]}px tall"
        assert img.dtype == np.float32
        assert img.max() <= 1.0


def test_prepare_glyphs_pads_one_column_each_side():
    raw = dict(ocr.load_glyphs())
    for char, padded in ocr.prepare_glyphs():
        assert padded.shape[1] == raw[char].shape[1] + 2
        assert not padded[:, 0].any() and not padded[:, -1].any()


def test_binarize_white_splits_on_the_brightness_threshold():
    frame = np.zeros((11, 3, 3), np.uint8)
    frame[:, 0] = ocr.BRIGHTNESS_THRESHOLD + 40   # lit text
    frame[:, 1] = ocr.BRIGHTNESS_THRESHOLD - 40   # dark chrome
    bw = ocr.binarize_white(frame)
    assert bw[:, 0].all()
    assert not bw[:, 1].any()


def test_detect_lines_finds_rows_on_the_game_stride(render_line):
    """Text rows sit at 13px intervals; detect_lines must land on each one.

    Each reported top is the line's true start or up to 2px above it — the
    function backs off deliberately so ascenders are never clipped.
    """
    strip = render_line("00:31:07 You lose 67 mana")
    gap = np.zeros((ocr.GAME_LINE_STRIDE - ocr.GLYPH_HEIGHT, strip.shape[1]), np.uint8)
    page = np.vstack([strip, gap, strip, gap, strip])

    tops = ocr.detect_lines(page)

    expected = [0, ocr.GAME_LINE_STRIDE, 2 * ocr.GAME_LINE_STRIDE]
    assert len(tops) == 3
    assert all(0 <= exp - top <= 2 for top, exp in zip(tops, expected, strict=True))


def test_remove_background_erases_matching_pixels():
    bg = np.full((11, 20, 3), 60, np.uint8)
    frame = bg.copy()
    frame[:, 5] = 220                       # a text pixel on top of the chrome
    cleaned = ocr.remove_background(frame, bg)
    assert not cleaned[:, 0].any()          # background gone
    assert cleaned[:, 5].any()              # text kept


def test_is_continuation_line_reads_the_indent():
    """Wrapped messages are indented past the timestamp column."""
    width = 200
    normal = np.zeros((11, width), np.uint8)
    normal[:, 2:8] = 255
    indented = np.zeros((11, width), np.uint8)
    indented[:, 40:60] = 255

    assert not ocr.is_continuation_line(normal)
    assert ocr.is_continuation_line(indented)
