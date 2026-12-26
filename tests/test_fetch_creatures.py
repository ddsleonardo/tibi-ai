"""Creature sprites: reading the wiki's answer about picture files."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "fetch_creatures", Path(__file__).parents[1] / "scripts" / "fetch_creatures.py")
fetch_creatures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_creatures)


def test_sprites_are_keyed_by_the_name_asked_for():
    found = fetch_creatures.parse_images({
        "normalized": [{"from": "File:enraged Squirrel.gif", "to": "File:Enraged Squirrel.gif"}],
        "pages": [
            {"title": "File:Enraged Squirrel.gif", "imageinfo": [{"url": "https://x/squirrel"}]},
            {"title": "File:Liodile.gif", "imageinfo": [{"url": "https://x/liodile"}]},
            {"title": "File:Nobody.gif", "missing": True},
        ],
    })
    assert found == {"enraged Squirrel": "https://x/squirrel", "Liodile": "https://x/liodile"}
