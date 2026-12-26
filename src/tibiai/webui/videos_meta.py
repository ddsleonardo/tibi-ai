"""
Video metadata sidecar load/save and on-disk video discovery.

output/videos.json schema (v1):
    {
      "version": 1,
      "videos": {
        "<filename.mp4>": {
          "dungeon": str,
          "party":   "solo" | "duo" | "team" | "",
          "level":   int | null,
          "tags":    list[str],
          "notes":   str
        }
      }
    }

Files on disk are the source of truth for *which* videos exist; videos.json
holds the per-video metadata. Stale entries (file no longer on disk) are
preserved in videos.json so re-adding the file restores its tags.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from tibiai.paths import REPO_ROOT, VIDEOS_DIR
from tibiai.paths import VIDEOS_META as META_PATH

__all__ = ["REPO_ROOT", "VIDEOS_DIR", "META_PATH"]

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm"}

Party = Literal["solo", "duo", "team", ""]
_VALID_PARTIES: set[str] = {"solo", "duo", "team", ""}


def _empty_meta() -> dict:
    return {"dungeon": "", "party": "", "level": None, "tags": [], "notes": ""}


def load_meta() -> dict:
    """Load videos.json, returning a structured dict. Creates the file if absent."""
    if not META_PATH.exists():
        return {"version": 1, "videos": {}}
    with open(META_PATH) as f:
        data = json.load(f)
    data.setdefault("version", 1)
    data.setdefault("videos", {})
    return data


def save_meta(meta: dict) -> None:
    META_PATH.write_text(json.dumps(meta, indent=2, ensure_ascii=False))


def discover_videos() -> list[str]:
    """Return sorted list of video filenames present in videos/."""
    if not VIDEOS_DIR.exists():
        return []
    return sorted(
        p.name for p in VIDEOS_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXTS
    )


def recorded_at(name: str) -> datetime:
    """When a recording was made: the date in its filename, else its mtime."""
    m = re.search(r"(\d{4}-\d\d-\d\d)(?:_(\d\d-\d\d-\d\d))?", name)
    if m:
        try:
            return datetime.strptime(f"{m[1]}_{m[2] or '00-00-00'}", "%Y-%m-%d_%H-%M-%S")
        except ValueError:   # digits that are not a date
            pass
    return datetime.fromtimestamp((VIDEOS_DIR / name).stat().st_mtime)


def list_videos() -> list[dict]:
    """Merge on-disk videos with their metadata. Adds empty meta for new ones."""
    meta = load_meta()
    on_disk = discover_videos()
    out = []
    for name in on_disk:
        m = meta["videos"].get(name) or _empty_meta()
        out.append({"name": name, **_empty_meta(), **m})
    return out


def get_video(name: str) -> dict | None:
    """Return one video's merged record, or None if file isn't on disk."""
    if name not in discover_videos():
        return None
    meta = load_meta()
    m = meta["videos"].get(name) or _empty_meta()
    return {"name": name, **_empty_meta(), **m}


def update_meta(name: str, updates: dict) -> dict:
    """Patch a video's metadata. Validates `party` and coerces `level`.

    Raises ValueError on invalid input; KeyError if the video isn't on disk.
    """
    if name not in discover_videos():
        raise KeyError(name)

    if "party" in updates and updates["party"] not in _VALID_PARTIES:
        raise ValueError(f"party must be one of {_VALID_PARTIES}, got {updates['party']!r}")
    if "level" in updates and updates["level"] is not None:
        try:
            updates["level"] = int(updates["level"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"level must be int or null, got {updates['level']!r}") from exc
    if "tags" in updates and not isinstance(updates["tags"], list):
        raise ValueError("tags must be a list of strings")

    meta = load_meta()
    current = meta["videos"].get(name) or _empty_meta()
    current.update(updates)
    meta["videos"][name] = current
    save_meta(meta)
    return {"name": name, **current}
