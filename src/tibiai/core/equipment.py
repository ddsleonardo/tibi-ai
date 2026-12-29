"""
equipment.py — Read worn equipment and its imbuements off a frame.

The inventory panel has no title bar, so it is found by the heart beside the
health bar, which every slot sits at a fixed distance from. A slot shows the
item's own 32x32 picture, unscaled, so it is compared with the official picture
of every item that fits there (data/items.json has the slots and ids). Those
pictures come from static.tibia.com once and are cached in ITEM_SPRITES.

Two things get in the way of a single comparison: charged items animate, and
their timer covers the bottom third. So the timer rows are left out, and the
caller passes several frames, of which the best one counts. The darkest value of
each pixel over all of them counts too: it wipes the sparkle off a worn ring.

Imbuements come from the Imbuements tracker, if it is open.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import av
import cv2
import numpy as np

from tibiai.core.windows import find_panels
from tibiai.paths import HEART_ICON, IMBUEMENTS_DIR, ITEM_SPRITES, ITEMS_JSON

SPRITE_URL = "https://static.tibia.com/images/charactertrade/objects/{}.gif"
WORKERS    = 4      # a free service; be gentle
SIZE       = 32

HEART_THRESHOLD = 0.90   # real ones score >= 0.94; a rescaled recording 0.83

# Slot → its top-left corner relative to the heart, and the wiki's slot names
# for what fits in it. A quiver goes in the shield slot and is a container.
SLOTS: dict[str, tuple[int, int, tuple[str, ...]]] = {
    "head":     (37, 29,  ("Head",)),
    "neck":     (0,  43,  ("Neck",)),
    "backpack": (74, 43,  ("Container",)),
    "armor":    (37, 65,  ("Body", "Torso")),
    "weapon":   (0,  79,  ("Weapon Hand", "Both Hands")),
    "shield":   (74, 79,  ("Shield Hand", "Shield", "Container", "Extra Slot")),
    "legs":     (37, 101, ("Legs",)),
    "ring":     (0,  115, ("Finger",)),
    "extra":    (74, 115, ("Extra Slot",)),
    "feet":     (37, 137, ("Feet",)),
}

MATCH_THRESHOLD = 0.88   # right items score >= 0.90
CLEAR_THRESHOLD = 0.80   # enough when nothing else comes within CLEAR_MARGIN
CLEAR_MARGIN    = 0.25
COLOR_WEIGHT    = 0.3    # score lost by an item in the opposite colour
SAME_CELL       = 0.60   # one item in the inventory and in the tracker, same frame
MATCH_MARGIN    = 0.015   # lead over the best item that looks different
SAME_LOOK       = 0.005  # closer than this, two items share one picture
EMPTY_MAX       = 90     # an empty slot only has a faint outline in it
SLOT_GRAY       = 38.0   # the slot's own background
TIMER_TOP       = 19     # first row a timer can cover

# --- Imbuements tracker: cells relative to the panel --------------------------
CELL_X, CELL_Y, CELL_PITCH = 12, 20, 37
MAX_IMBUEMENTS = 3
ICON_ROWS      = slice(14, 27)          # below the timer, above the tier dots
DOT_ROWS, DOT_COLS = slice(26, 30), (9, 14, 19)
DOT_RED        = 28                     # how much redder a dot is than its cell
ICON_MAX_DIFF  = 8.0                    # mean absolute difference, 0-255; two shields
                                        # of different colours are 12 apart
TIERS          = {1: "Basic", 2: "Intricate", 3: "Powerful"}


# ---------------------------------------------------------------------------
# Item pictures
# ---------------------------------------------------------------------------

def _download(item_id: int) -> None:
    req = urllib.request.Request(SPRITE_URL.format(item_id), headers={"User-Agent": "tibi-ai"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        data = b""                      # no such picture; don't ask again
    (ITEM_SPRITES / f"{item_id}.gif").write_bytes(data)


def _read_gif(path) -> list[np.ndarray]:
    """Every 32x32 animation frame as RGBA."""
    if not path.stat().st_size:
        return []
    with av.open(str(path)) as c:
        frames = [f.to_ndarray(format="rgba") for f in c.decode(video=0)]
    return [f for f in frames if f.shape[:2] == (SIZE, SIZE)]


def _soft(img: np.ndarray) -> np.ndarray:
    """Blur a little, as the video's own compression does."""
    return cv2.GaussianBlur(img.astype(np.float32), (3, 3), 0.6)


@dataclass
class Library:
    """The pictures of everything that fits one kind of slot."""

    items: list[tuple[str, int]]        # (name, id) of each picture
    images: np.ndarray                  # (n, 32, 32, 3) BGR over the slot's gray
    opaque: np.ndarray                  # (n, 32, 32) where the item itself is


def load_library() -> dict[str, Library]:
    """Return {wiki slot name: Library}, downloading what is not cached yet."""
    items = [it for it in json.loads(ITEMS_JSON.read_text()) if it.get("slot") and it.get("itemid")]
    ITEM_SPRITES.mkdir(parents=True, exist_ok=True)
    missing = sorted({i for it in items for i in it["itemid"]
                      if not (ITEM_SPRITES / f"{i}.gif").exists()})
    if missing:
        print(f"Downloading {len(missing)} item pictures (once) ...", flush=True)
        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(_download, missing))

    names, images, opaque = defaultdict(list), defaultdict(list), defaultdict(list)
    for it in items:
        for item_id in it["itemid"]:
            for rgba in _read_gif(ITEM_SPRITES / f"{item_id}.gif"):
                over = np.where(rgba[..., 3:] > 127, rgba[..., 2::-1], SLOT_GRAY)
                names[it["slot"]].append((it["name"], item_id))
                images[it["slot"]].append(_soft(over))
                opaque[it["slot"]].append(rgba[..., 3] > 127)
    return {slot: Library(names[slot], np.stack(images[slot]), np.stack(opaque[slot]))
            for slot in names}


# ---------------------------------------------------------------------------
# Equipment slots
# ---------------------------------------------------------------------------

def find_inventory(frame: np.ndarray) -> tuple[int, int] | None:
    """Return the top-left corner of the health bar's heart, or None."""
    scores = cv2.matchTemplate(frame, cv2.imread(str(HEART_ICON)), cv2.TM_CCOEFF_NORMED)
    _, best, _, loc = cv2.minMaxLoc(scores)
    return loc if best >= HEART_THRESHOLD else None


def _has_timer(cell: np.ndarray) -> bool:
    low = cell[TIMER_TOP + 1:].astype(np.int16)
    return int(((low.min(2) > 120) & (low.max(2) - low.min(2) < 30)).sum()) > 25


def _similarity(pixels: np.ndarray, images: np.ndarray) -> np.ndarray:
    """Correlation of one picture with each of many."""
    a = pixels.reshape(-1) - pixels.mean()
    b = images.reshape(len(images), -1)
    b = b - b.mean(1, keepdims=True)
    return (b @ a) / (np.linalg.norm(b, axis=1) * np.linalg.norm(a) + 1e-6)


def _scores(pixels: np.ndarray, lib: Library, rows: int) -> np.ndarray:
    """How well each picture fits, from its top ``rows`` rows. Correlation alone
    can't tell a gray ring from a white one, so being off in colour costs."""
    images, opaque = lib.images[:, :rows], lib.opaque[:, :rows]
    off = np.abs(images - pixels).mean(3)
    off = (off * opaque).sum((1, 2)) / np.maximum(opaque.sum((1, 2)), 1)
    return _similarity(pixels, images) - COLOR_WEIGHT * off / 255


def _pick(scores: dict[tuple[str, int], float], timer: bool) -> tuple[str, int, float] | None:
    """The item the scores point to, or None if they don't single one out."""
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    if not ranked:
        return None
    (name, _), best = ranked[0]
    # "Sigil" and "Charged Sigil" look alike, often exactly alike. They are one
    # item in two states, and the charged one is the one with a timer.
    family = [(n, i, s) for (n, i), s in ranked
              if best - s < SAME_LOOK or (best - s < 2 * MATCH_MARGIN and (name in n or n in name))]
    kin  = {n for n, _, _ in family}
    lead = best - next((s for (n, _), s in ranked if n not in kin), -1.0)
    if not ((best >= MATCH_THRESHOLD and lead >= MATCH_MARGIN)
            or (best >= CLEAR_THRESHOLD and lead >= CLEAR_MARGIN)):
        return None
    return (max if timer else min)(family, key=lambda f: (len(f[0]), f[2]))


def _cell(frame: np.ndarray, x: int, y: int) -> np.ndarray | None:
    cell = frame[y:y + SIZE, x:x + SIZE] if x >= 0 and y >= 0 else frame[:0]
    return cell if cell.shape[:2] == (SIZE, SIZE) else None


def _data_uri(img: np.ndarray) -> str:
    return "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", img)[1]).decode()


def read_slots(frames: list[np.ndarray], heart: tuple[int, int],
               library: dict[str, Library]) -> dict[str, dict]:
    """Return {slot: {item, id, score}} for every slot with something in it.

    An item that could not be told apart has ``item`` None and an ``image``.
    """
    out = {}
    for slot, (dx, dy, kinds) in SLOTS.items():
        x, y = heart[0] + dx, heart[1] + dy
        cells = [c for f in frames if (c := _cell(f, x, y)) is not None]
        if not cells:
            continue
        timer  = _has_timer(cells[0])
        rows   = TIMER_TOP if timer else SIZE
        scores: dict[tuple[str, int], float] = {}
        for cell in [*cells, np.min(cells, axis=0)]:
            soft = _soft(cell)[:rows]
            for lib in (library[k] for k in kinds if k in library):
                for item, s in zip(lib.items, _scores(soft, lib, rows), strict=True):
                    scores[item] = max(scores.get(item, -1.0), float(s))
        best = _pick(scores, timer)
        if best:
            out[slot] = {"item": best[0], "id": best[1], "score": round(best[2], 3)}
        # Only now: some items are as dark as an empty slot.
        elif np.percentile(cells[0].max(2), 98) >= EMPTY_MAX:
            out[slot] = {"item": None, "image": _data_uri(cells[0])}
    return out


# ---------------------------------------------------------------------------
# Imbuements
# ---------------------------------------------------------------------------

def _load_icons() -> dict[str, np.ndarray]:
    return {p.stem.replace("_", " ").title(): cv2.imread(str(p))
            for p in sorted(IMBUEMENTS_DIR.glob("*.png"))}


def _tier(cell: np.ndarray) -> int:
    """How many of the three dots at the bottom are lit red."""
    bgr = cell.astype(np.int16)
    red = bgr[..., 2] - bgr[..., :2].max(2)
    lit = red[DOT_ROWS] - np.median(red[ICON_ROWS, :6]) > DOT_RED
    return sum(bool(lit[:, c:c + 3].any()) for c in DOT_COLS)


def _name_imbuement(cell: np.ndarray, icons: dict[str, np.ndarray]) -> str | None:
    diffs = {name: float(cv2.absdiff(cell[ICON_ROWS], icon[ICON_ROWS]).mean())
             for name, icon in icons.items()}
    name = min(diffs, key=diffs.get, default=None)
    if name is None or diffs[name] > ICON_MAX_DIFF:
        return None
    return f"{TIERS.get(_tier(cell), '')} {name}".strip()


def read_imbuements(frame: np.ndarray, heart: tuple[int, int]) -> dict[str, list[dict]] | None:
    """Return {slot: [{name, image}]}, or None if the tracker is not open.

    Each row of the tracker starts with the item, which is matched to the slot
    showing the same picture. ``name`` is None for an icon not in
    IMBUEMENTS_DIR; slots with no imbuement in them are left out.
    """
    panel = next((p for p in find_panels(frame) if p.title.startswith("Imbuements")), None)
    if panel is None:
        return None
    worn = {slot: _soft(c)[:TIMER_TOP] for slot, (dx, dy, _) in SLOTS.items()
            if (c := _cell(frame, heart[0] + dx, heart[1] + dy)) is not None}
    icons, out = _load_icons(), {}
    for y in range(panel.y + CELL_Y, panel.y + panel.h - SIZE, CELL_PITCH):
        item = _cell(frame, panel.x + CELL_X, y)
        if item is None or not worn:
            break
        alike = _similarity(_soft(item)[:TIMER_TOP], np.stack(list(worn.values())))
        if alike.max() < SAME_CELL:
            break
        found = []
        for n in range(1, MAX_IMBUEMENTS + 1):
            cell = _cell(frame, panel.x + CELL_X + n * CELL_PITCH, y)
            if cell is None:
                break
            saturation = np.ptp(cell.reshape(-1, 3).mean(0))
            if saturation < 5:          # bare stone, or an unused imbuement slot
                continue
            found.append({"name": _name_imbuement(cell, icons), "image": _data_uri(cell)})
        out[list(worn)[int(alike.argmax())]] = found
    return out
