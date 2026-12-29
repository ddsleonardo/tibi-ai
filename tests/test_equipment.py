"""Naming worn items from their picture, and imbuements from the tracker."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from tibiai.core import equipment as eq
from tibiai.paths import HEART_ICON, IMBUEMENTS_DIR


def _ring(bgr, size=9) -> np.ndarray:
    img = np.full((32, 32, 3), eq.SLOT_GRAY, np.uint8)
    cv2.circle(img, (15, 11), size, bgr, 3)
    return img


def _library(**pictures) -> dict[str, eq.Library]:
    imgs = list(pictures.values())
    return {"Finger": eq.Library(
        [(n.replace("_", " "), i) for i, n in enumerate(pictures)],
        np.stack([eq._soft(p) for p in imgs]),
        np.stack([(p != eq.SLOT_GRAY).any(2) for p in imgs]))}


RED, WHITE, GRAY = (40, 40, 220), (230, 230, 230), (130, 130, 130)
LIBRARY = _library(Red_Ring=_ring(RED), White_Ring=_ring(WHITE), Gray_Ring=_ring(GRAY))


def _frame(cell: np.ndarray, timer=False) -> np.ndarray:
    """A screen with the heart at (50, 40) and ``cell`` in the ring slot."""
    frame = np.full((300, 300, 3), 70, np.uint8)
    heart = cv2.imread(str(HEART_ICON))
    frame[40:40 + heart.shape[0], 50:50 + heart.shape[1]] = heart
    if timer:
        cell = cell.copy()
        cv2.putText(cell, "38m", (1, 31), cv2.FONT_HERSHEY_PLAIN, 0.8, (200, 200, 200), 1)
    dx, dy, _ = eq.SLOTS["ring"]
    frame[40 + dy:72 + dy, 50 + dx:82 + dx] = cell
    return frame


def _read(frames, library=LIBRARY) -> dict | None:
    heart = eq.find_inventory(frames[0])
    assert heart == (50, 40)
    return eq.read_slots(frames, heart, library).get("ring")


@pytest.mark.parametrize(("colour", "name"), [(WHITE, "White Ring"), (GRAY, "Gray Ring")])
def test_items_of_one_shape_are_told_apart_by_colour(colour, name):
    assert _read([_frame(_ring(colour), timer=True)])["item"] == name


def test_a_sparkle_that_moves_is_ignored():
    frames = []
    for x in (8, 14, 21):
        cell = _ring(RED)
        cv2.line(cell, (x - 4, 8), (x + 4, 8), (255, 255, 255), 3)
        cv2.line(cell, (x, 2), (x, 16), (255, 255, 255), 3)
        frames.append(_frame(cell, timer=True))
    assert _read(frames)["item"] == "Red Ring"


def test_the_timer_picks_the_charged_one_of_two_identical_pictures():
    library = _library(Sigil=_ring(RED), Charged_Sigil=_ring(RED), Other=_ring(WHITE, 4))
    assert _read([_frame(_ring(RED))], library)["item"] == "Sigil"
    assert _read([_frame(_ring(RED), timer=True)], library)["item"] == "Charged Sigil"


def test_an_unknown_item_is_shown_and_not_guessed():
    cell = np.full((32, 32, 3), eq.SLOT_GRAY, np.uint8)
    cv2.rectangle(cell, (3, 3), (28, 8), (0, 200, 0), -1)
    ring = _read([_frame(cell)])
    assert ring["item"] is None
    assert ring["image"].startswith("data:image/png")


def test_an_empty_slot_is_left_out():
    assert _read([_frame(np.full((32, 32, 3), eq.SLOT_GRAY, np.uint8))]) is None


def test_no_heart_means_no_inventory():
    assert eq.find_inventory(np.full((300, 300, 3), 70, np.uint8)) is None


def test_every_committed_imbuement_icon_reads_as_itself():
    icons = eq._load_icons()
    assert len(icons) == len(list(IMBUEMENTS_DIR.glob("*.png"))) > 0
    for name, cell in icons.items():
        assert eq._name_imbuement(cell, icons) == f"Powerful {name}"


def test_a_shield_of_another_colour_is_another_imbuement():
    icons = eq._load_icons()
    red = icons["Cloud Fabric"].copy()
    shield = np.ptp(red.astype(int), axis=2) > 90
    red[shield, 0] = 20         # magenta without its blue: Dragon Hide's red
    assert eq._name_imbuement(red, icons) is None
