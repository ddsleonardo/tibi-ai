"""Game window detection, on synthetic frames drawn with the client's own offsets."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from tibiai import paths
from tibiai.core import windows

FH, FW = 600, 1000
STONE, LINE, TEXT = 57, 118, 195


def _panel(gray: np.ndarray, x: int, y: int, h: int, title: np.ndarray) -> None:
    """Draw one sidebar panel, and the border of whatever sits below it."""
    button = cv2.imread(str(paths.CLOSE_BUTTON), cv2.IMREAD_GRAYSCALE)
    cx, cy = x + windows.PANEL_LEFT, y + windows.PANEL_TOP
    gray[cy : cy + button.shape[0], cx : cx + button.shape[1]] = button
    text = gray[cy + 1 : cy + 1 + title.shape[0], x + 19 : x + 19 + title.shape[1]]
    text[title > 0] = TEXT
    gray[y : y + 2, x : x + 174] = LINE
    gray[y + h - 1, x + 16 : x + 172] = LINE
    gray[y + h + 3 : y + h + 5, x : x + 174] = LINE


def test_panels_are_found_with_their_titles(render_line):
    gray = np.full((FH, FW), STONE, np.uint8)
    _panel(gray, 0, 0, 16, render_line("Quest Tracker"))         # minimised
    _panel(gray, 0, 19, 169, render_line("Supply Analyser"))
    _panel(gray, 176, 0, 175, render_line("Imbuements"))
    gray[100, 16:172] = LINE                                     # separator inside a panel

    got = [(p.title, p.x, p.y, p.w, p.h) for p in windows.find_panels(gray)]
    assert got == [
        ("Quest Tracker",   0,   0,  175, 16),
        ("Supply Analyser", 0,   19, 175, 169),
        ("Imbuements",      176, 0,  175, 175),
    ]


def test_a_frame_without_panels_yields_none():
    assert windows.find_panels(np.full((FH, FW, 3), STONE, np.uint8)) == []


Y_TOP, Y_BOTTOM = 330, 560


@pytest.fixture
def chat() -> np.ndarray:
    """Both chat panes: Local Chat over columns 100-400, Server Log 403-900."""
    gray = np.full((FH, FW), STONE, np.uint8)
    for a, b in ((100, 400), (403, 900)):
        gray[Y_TOP, a : b + 1] = LINE
        gray[Y_BOTTOM, a + 2 : b - 1] = LINE
        for x in (a, b - 14, b - 2):          # border, scrollbar divider, border
            gray[Y_TOP : Y_BOTTOM + 1, x] = LINE
        for y in range(Y_BOTTOM - 25, Y_TOP + 5, -13):
            gray[y : y + 8, a + 5 : a + 5 + (b - a) // 2 : 2] = TEXT
    gray[Y_BOTTOM + 20, 100:900] = LINE       # panel border below the input box
    return gray


EXPECTED = {
    "local_chat": {"x": 101, "y": 331, "w": 285, "h": 230},
    "server_log": {"x": 404, "y": 331, "w": 482, "h": 230},
}


def test_chat_regions_are_the_exact_pane_interiors(chat):
    assert windows.find_chat_regions(chat) == EXPECTED


def test_a_broken_top_rule_is_still_found(chat):
    """Compression can drop a pixel or two below the threshold."""
    chat[Y_TOP, [250, 398, 399]] = STONE
    assert windows.find_chat_regions(chat) == EXPECTED


def test_the_scrollbar_is_left_out_before_it_appears(chat):
    chat[Y_TOP + 1 : Y_BOTTOM, 386] = STONE
    assert windows.find_chat_regions(chat) == EXPECTED


def test_a_rescaled_recording_is_not_recognised(chat):
    small = cv2.resize(chat, None, fx=0.8, fy=0.8, interpolation=cv2.INTER_AREA)
    assert windows.find_chat_regions(small) is None


def test_the_game_view_is_found_from_its_lit_borders():
    gray = np.full((FH, FW), STONE, np.uint8)
    x, w, bottom = 300, 452, 370
    h = 330                                  # (452 - 2) * 11 / 15
    gray[bottom, x : x + w] = LINE
    gray[bottom - h : bottom, x + w - 1] = LINE

    assert windows.find_game_view(gray) == (x, bottom - h, w, h)


def test_a_rule_without_a_side_border_is_not_the_game_view():
    gray = np.full((FH, FW), STONE, np.uint8)
    gray[370, 300:752] = LINE
    assert windows.find_game_view(gray) is None
