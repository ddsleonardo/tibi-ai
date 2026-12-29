"""
Detect per-step pipeline status from artifact files on disk.

Each pipeline step is "done" when its known marker files all exist under
output/<video_stem>/. Status values:
    "not_started"  — no markers
    "done"         — all required markers exist
    "in_progress"  — reserved for the task runner (Phase 2); not detected here

This module is intentionally read-only: it only inspects the filesystem.
"""

from __future__ import annotations

from pathlib import Path

from tibiai.paths import OUTPUT_ROOT

# Marker files (relative to output/<stem>/) that prove a step has run.
# A step is "done" iff every entry in its list exists.
_STEP_MARKERS: dict[str, list[str]] = {
    "calibrate": [
        "_calibration/calibration.json",
        "_calibration/bg_local_chat.png",
        "_calibration/bg_server_log.png",
    ],
    "frame_harvest": [
        "_frames_local_chat/_manifest.json",
        "_frames_server_log/_manifest.json",
    ],
    "overlap_crops": [
        "_crops_local_chat/_manifest.json",
        "_crops_server_log/_manifest.json",
    ],
    "ocr_sample": ["_ocr_sample/results.json"],
    "run_ocr": [
        "server_log.json",
        "local_chat.json",
    ],
    "postprocess": [
        "battle_log.json",
        "spell_log.json",
        "loot_log.json",
    ],
    "damage_summary": ["damage.csv"],
    "loot_summary":   ["loot.csv"],
    # Written even when there was nothing to read. Not in STEP_ORDER: they are
    # shown outside the Pipeline tab, and nothing downstream waits for them.
    "proficiency":    ["proficiency.json"],
    "equipment":      ["equipment.json"],
}

# Extra files deleted on full reset (beyond the markers themselves).
# These are caches or accumulated state that should be wiped so the step
# runs as if it had never been run before.
_STEP_RESET_EXTRAS: dict[str, list[str]] = {
    # The parsed logs come from the text, so they go with it. The answers in
    # entity_map.json stay.
    "run_ocr": [
        *_STEP_MARKERS["postprocess"],
        "rejected_log.json",
    ],
    "calibrate": [
        "_calibration/windows.json",
        "_calibration/windows.png",
    ],
    "postprocess": [
        "entity_map.json",
        "rejected_log.json",
    ],
}

# Order in which steps appear in the UI.
STEP_ORDER: list[str] = [
    "calibrate",
    "frame_harvest",
    "overlap_crops",
    "ocr_sample",
    "run_ocr",
    "postprocess",
    "damage_summary",
    "loot_summary",
]


def _video_output_dir(video_filename: str) -> Path:
    """Return output/<stem>/ for a given video filename (with extension)."""
    return OUTPUT_ROOT / Path(video_filename).stem


def step_status(video_filename: str, step: str) -> str:
    """Return 'done' or 'not_started' for a single step."""
    if step not in _STEP_MARKERS:
        raise ValueError(f"unknown step: {step}")
    out_dir = _video_output_dir(video_filename)
    markers = _STEP_MARKERS[step]
    return "done" if all((out_dir / m).exists() for m in markers) else "not_started"


def all_step_statuses(video_filename: str) -> dict[str, str]:
    """Return {step_name: status} for every known step."""
    return {step: step_status(video_filename, step) for step in STEP_ORDER}


def reset_step(video_filename: str, step: str) -> list[str]:
    """Delete marker files and any extra reset files for a step."""
    if step not in _STEP_MARKERS:
        raise ValueError(f"unknown step: {step}")
    out_dir = _video_output_dir(video_filename)
    deleted: list[str] = []
    for m in _STEP_MARKERS[step] + _STEP_RESET_EXTRAS.get(step, []):
        p = out_dir / m
        if p.exists():
            p.unlink()
            deleted.append(m)
    return deleted
