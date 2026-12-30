"""
FastAPI entry point for the tibi-ai web UI.

Run with:
    tibiai serve
    # or: uvicorn tibiai.webui.main:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import re
import socket
import urllib.error
import urllib.request
from collections.abc import AsyncIterator
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from tibiai import paths
from tibiai.tools import ocr_sample
from tibiai.webui import (
    auto_process,
    charm_planner,
    frame_skips,
    media,
    pipeline_state,
    report,
    tasks,
    videos_meta,
)

# Every path this module touches, named once. `paths` is the single source of
# truth; these are local aliases so the handlers below stay readable.
OUTPUT_ROOT          = paths.OUTPUT_ROOT
_FONT_WORDS_DIR      = paths.WORDS_DIR
_WORDS_META_PATH     = paths.WORDS_META
_ITEMS_PATH          = paths.ITEMS_JSON
_CREATURES_PATH      = paths.CREATURES_JSON
_HUNTING_PLACES_PATH = paths.HUNTING_PLACES_JSON
_HUNT_PRESETS_PATH   = paths.HUNT_PRESETS

_weapons_cache:        list[dict] | None = None
_creatures_cache:      list[dict] | None = None
_hunting_places_cache: list[dict] | None = None

# A fresh checkout has no output/ or videos/ yet, and the static mount at the
# bottom of this module needs output/ to exist before the app is built.
paths.ensure_data_roots()


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Process recent recordings for as long as the backend is up."""
    watcher = asyncio.create_task(auto_process.watch())
    yield
    watcher.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await watcher


app = FastAPI(title="tibi-ai webui", lifespan=_lifespan)

# Dev: Vite serves the frontend on :5173 and proxies /api -> :8000, but allow
# direct CORS too so the frontend can be opened standalone during development.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TagsUpdate(BaseModel):
    dungeon: str | None = None
    party:   str | None = None      # "solo" | "duo" | "team" | ""
    level:   int | None = None
    tags:    list[str] | None = None
    notes:   str | None = None


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/videos")
def list_videos() -> list[dict]:
    videos = videos_meta.list_videos()
    for v, info in zip(videos, media.probe_all(v["name"] for v in videos), strict=True):
        v["status"] = pipeline_state.all_step_statuses(v["name"])
        v["media"]  = info
    return videos


@app.get("/api/summaries")
def get_summaries() -> dict:
    """Headline numbers of every analysed hunt, keyed by video stem."""
    return report.build_summaries()


@app.get("/api/videos/{name}")
def get_video(name: str) -> dict:
    rec = videos_meta.get_video(name)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    rec["status"] = pipeline_state.all_step_statuses(name)
    rec["media"]  = media.probe(name)
    return rec


@app.get("/api/steps")
def list_steps() -> list[str]:
    """Canonical step order for the UI."""
    return pipeline_state.STEP_ORDER


@app.put("/api/videos/{name}/tags")
def update_tags(name: str, body: TagsUpdate) -> dict:
    updates = body.model_dump(exclude_unset=True)   # an explicit null clears the level
    try:
        return videos_meta.update_meta(name, updates)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"video not found: {name}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/videos/{name}/run/{step}")
async def run_step(name: str, step: str, bg_extend: float | None = None,
                   random_frames: bool = False) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    # For calibration, let the caller extend the empty-frame search past the
    # default window. Merge onto the step's default args so --no-browser is kept.
    extra_args = None
    if step == "calibrate" and bg_extend is not None and bg_extend > 0:
        extra_args = [*tasks._STEP_EXTRA_ARGS.get(step, []), "--bg-extend", str(bg_extend)]
    elif step == "ocr_sample" and random_frames:
        extra_args = ["--random"]
    try:
        task = await tasks.start_task(name, step, extra_args=extra_args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"task_id": task.task_id, "status": task.status}


@app.post("/api/videos/{name}/reset/{step}")
async def reset_step(name: str, step: str) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    try:
        deleted = pipeline_state.reset_step(name, step)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"deleted": deleted}


@app.get("/api/tasks")
def list_tasks(video: str | None = None) -> list[dict]:
    return tasks.list_tasks(video)


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"task not found: {task_id}")
    return task.snapshot()


@app.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: str) -> dict:
    task = tasks.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"task not found: {task_id}")
    signalled = await tasks.cancel_task(task_id)
    return {"task_id": task_id, "signalled": signalled}


# ── Video thumbnail ────────────────────────────────────────────────────────────

@app.get("/api/videos/{name}/thumbnail")
def get_thumbnail(name: str, view: Literal["full", "game"] = "full") -> Response:
    """Serve a mid-video still: the whole frame, or only the game world."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    try:
        data = media.still(name, view)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return Response(content=data, media_type="image/jpeg",
                    headers={"Cache-Control": "max-age=3600"})


# ── Calibration result viewer ─────────────────────────────────────────────────

_CAL_IMAGES = {"bg_local_chat.png", "bg_server_log.png", "linemap_local_chat.png",
               "linemap_server_log.png", "windows.png"}


@app.get("/api/videos/{name}/calibration")
def get_calibration(name: str) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "_calibration" / "calibration.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="calibration not done yet")
    return _read_json(path)  # type: ignore[return-value]


@app.get("/api/videos/{name}/windows")
def get_windows(name: str) -> dict:
    """Return the game windows found by calibration, and its warnings."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "_calibration" / "windows.json"
    if not path.exists():   # calibrated before windows were recorded
        return {"windows": [], "warnings": []}
    return _read_json(path)  # type: ignore[return-value]


@app.get("/api/videos/{name}/calibration/{filename}")
def get_calibration_image(name: str, filename: str) -> Response:
    if filename not in _CAL_IMAGES:
        raise HTTPException(status_code=404, detail=f"unknown calibration file: {filename}")
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "_calibration" / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="file not found")
    return Response(content=path.read_bytes(), media_type="image/png")


# ── Calibrate readiness probe ──────────────────────────────────────────────────

_CAL = "http://127.0.0.1:8765"


@app.get("/api/calibrate/ready")
def calibrate_ready() -> dict:
    """Check whether calibrate.py's HTTP server is up on port 8765."""
    try:
        with socket.create_connection(("127.0.0.1", 8765), timeout=0.5):
            return {"ready": True}
    except OSError:
        return {"ready": False}


@app.get("/api/calibrate/ui", response_class=HTMLResponse)
def calibrate_ui() -> HTMLResponse:
    """Proxy calibrate.py's HTML page, rewriting internal paths to stay same-origin."""
    try:
        with urllib.request.urlopen(f"{_CAL}/") as r:
            html = r.read().decode()
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=503, detail="Calibration server not running") from exc
    html = html.replace('src="/frame.png"', 'src="/api/calibrate/frame.png"')
    html = html.replace("fetch('/save',", "fetch('/api/calibrate/save',")
    html = html.replace("fetch('/status')", "fetch('/api/calibrate/status')")
    return HTMLResponse(html)


@app.get("/api/calibrate/status")
def calibrate_status() -> dict:
    """Proxy the calibration progress the page polls after confirming."""
    try:
        with urllib.request.urlopen(f"{_CAL}/status") as r:
            return json.loads(r.read())
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=503, detail="Calibration server not running") from exc


@app.get("/api/calibrate/frame.png")
def calibrate_frame() -> Response:
    """Proxy the frame image from calibrate.py's server."""
    try:
        with urllib.request.urlopen(f"{_CAL}/frame.png") as r:
            data = r.read()
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=503, detail="Calibration server not running") from exc
    return Response(content=data, media_type="image/png")


@app.post("/api/calibrate/save")
async def calibrate_save(request: Request) -> Response:
    """Forward the region-save POST to calibrate.py's server."""
    body = await request.body()
    req = urllib.request.Request(
        f"{_CAL}/save",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as r:
            text = r.read()
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=503, detail="Calibration server not running") from exc
    return Response(content=text, media_type="text/plain")


# ── Per-video interactive-step data endpoints ──────────────────────────────────

def _output_dir(name: str) -> Path:
    return OUTPUT_ROOT / Path(name).stem


def _read_json(path: Path) -> dict | list:
    if not path.exists():
        return {}
    with open(path) as f:
        return json.load(f)


def _write_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


# Character build

class BuildBody(BaseModel):
    vocation: str = "knight"
    level: int | None = None
    skill: int | None = None
    magic_level: int | None = None
    weapon: str = ""
    crit_chance: float = 10.0
    crit_damage: float = 50.0
    perks: list[str] = []
    bounty_bonus: float = 0.0
    prey_bonus: float = 0.0
    proficiency_locked: bool = False


# Battle report (DB-backed, computed live)

@app.get("/api/videos/{name}/report")
def get_report(name: str) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_report(Path(name).stem)


@app.get("/api/videos/{name}/instances")
def get_instances(name: str, start: int | None = None, end: int | None = None) -> dict:
    """Flat damage-instance table for the frame viewer (optionally frame-windowed)."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_instances(Path(name).stem, start=start, end=end)


@app.get("/api/videos/{name}/spell-usage")
def get_spell_usage(name: str, player: str | None = None) -> dict:
    """Damage events grouped by source, for the spell-usage chart."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_spell_usage(Path(name).stem, player=player)


@app.get("/api/videos/{name}/cast-intervals")
def get_cast_intervals(name: str, player: str | None = None) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_cast_intervals(Path(name).stem, player=player)


@app.get("/api/videos/{name}/charm-usage")
def get_charm_usage(name: str, player: str | None = None) -> dict:
    """Charm triggers + trigger rate per charm, for the charm charts."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_charm_usage(Path(name).stem, player=player)


@app.get("/api/videos/{name}/crit-rates")
def get_crit_rates(name: str, player: str | None = None) -> dict:
    """Critical-hit ratios per creature and per spell, for the crit-rate charts."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_crit_rates(Path(name).stem, player=player)


@app.get("/api/videos/{name}/damage-spread")
def get_damage_spread(name: str, player: str | None = None) -> dict:
    """Per-spell damage distributions (per hit and per cast), for the box plots."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_damage_spread(Path(name).stem, player=player)


@app.get("/api/videos/{name}/creature-healing")
def get_creature_healing(name: str) -> dict:
    """Per-creature self-heal distributions, for the healing box plot."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_creature_healing(Path(name).stem)


@app.get("/api/videos/{name}/damage-taken")
def get_damage_taken(name: str, player: str) -> dict:
    """What each creature did to a player, per hit and per moment."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_damage_taken(Path(name).stem, player)


@app.get("/api/videos/{name}/taken-instances")
def get_taken_instances(name: str) -> dict:
    """Every hit creatures landed on players, for the frame viewer."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_taken_instances(Path(name).stem)


@app.get("/api/videos/{name}/kill-timeline")
def get_kill_timeline(name: str) -> dict:
    """Every kill's time in the video, and the stretches without one."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_kill_timeline(Path(name).stem, media.probe(name)["duration_s"])


@app.get("/api/videos/{name}/loot-summary")
def get_loot_summary(name: str) -> dict:
    """Per-creature loot drops, for the loot table on the summary tab."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_loot_summary(Path(name).stem)


class ItemValueUpdate(BaseModel):
    item:  str
    value: int | None = None       # null clears the override


@app.get("/api/item-values")
def get_item_values() -> dict:
    """The user's NPC unit-price overrides, keyed by lowercased item name."""
    return report.load_item_value_overrides()


@app.put("/api/item-values")
def put_item_value(body: ItemValueUpdate) -> dict:
    """Set (or, with a null value, clear) one item's unit price.

    Prices are a property of the item, not of the hunt, so the override is
    global: every video's loot table picks it up on its next read.
    """
    key = body.item.strip().lower()
    if not key:
        raise HTTPException(status_code=400, detail="item is required")
    if body.value is not None and body.value < 0:
        raise HTTPException(status_code=400, detail="value must not be negative")
    values = report.load_item_value_overrides()
    if body.value is None:
        values.pop(key, None)
    else:
        values[key] = body.value
    _write_json(paths.ITEM_VALUES, dict(sorted(values.items())))
    return values


@app.get("/api/videos/{name}/mana-drain")
def get_mana_drain(name: str) -> dict:
    """Per-creature mana-drain distributions, for the mana-drain box plot."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return report.build_creature_mana_drain(Path(name).stem)


@app.get("/api/videos/{name}/frame/{frame_no}")
def get_frame(name: str, frame_no: int, w: int = 0) -> Response:
    """Serve a single video frame by frame index as JPEG (for the frame viewer).

    ``w`` is the target width; omit it (or pass <= 0) to serve the frame at its
    original resolution. Any positive width only ever downscales, never upscales.
    """
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    if frame_no < 0:
        raise HTTPException(status_code=400, detail="frame_no must be >= 0")
    video_path = videos_meta.VIDEOS_DIR / name
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise HTTPException(status_code=500, detail="could not open video")
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        target = min(frame_no, total - 1) if total > 0 else frame_no
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, target))
        ok, frame = cap.read()
        if not ok:
            raise HTTPException(status_code=404, detail="could not read frame")
        h, fw = frame.shape[:2]
        if w > 0:
            tw = min(max(w, 160), 4096)
            if fw > tw:
                frame = cv2.resize(frame, (tw, int(h * tw / fw)), interpolation=cv2.INTER_AREA)
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        return Response(content=buf.tobytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})
    finally:
        cap.release()


@app.get("/api/videos/{name}/build")
def get_build(name: str) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return _read_json(_output_dir(name) / "build.json")  # type: ignore[return-value]


@app.put("/api/videos/{name}/build")
def put_build(name: str, body: BuildBody) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "build.json"
    data = body.model_dump()
    _write_json(path, data)
    return data


# Entity map (postprocess)

class EntityMapUpdate(BaseModel):
    you: str | None = None
    entities: dict[str, str] | None = None   # name → "player" | "creature"
    corrected: dict[str, str] | None = None  # name → corrected creature name


@app.get("/api/videos/{name}/entity-map")
def get_entity_map(name: str) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return _read_json(_output_dir(name) / "entity_map.json")  # type: ignore[return-value]


@app.put("/api/videos/{name}/entity-map")
def put_entity_map(name: str, body: EntityMapUpdate) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "entity_map.json"
    existing: dict = _read_json(path)  # type: ignore[assignment]
    if body.you is not None:
        existing["_you"] = body.you
    for entity_name, kind in (body.entities or {}).items():
        if kind not in ("player", "creature"):
            raise HTTPException(status_code=400, detail=f"invalid kind: {kind!r}")
        existing[entity_name] = kind
    for entity_name, corrected in (body.corrected or {}).items():
        existing[f"_name:{entity_name}"] = corrected
    _write_json(path, existing)
    return existing


# Summons (damage_summary)

class SummonsUpdate(BaseModel):
    summons: list[str]


@app.get("/api/videos/{name}/summons")
def get_summons(name: str) -> list:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    result = _read_json(_output_dir(name) / "summons.json")
    return result if isinstance(result, list) else []


@app.put("/api/videos/{name}/summons")
def put_summons(name: str, body: SummonsUpdate) -> list:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    _write_json(_output_dir(name) / "summons.json", body.summons)
    return body.summons


@app.delete("/api/videos/{name}/summons")
def delete_summons(name: str) -> dict:
    """Clear the cached summons classification so damage_summary re-prompts."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "summons.json"
    existed = path.exists()
    path.unlink(missing_ok=True)
    return {"cleared": existed}


# ── Word-glyph candidate review ───────────────────────────────────────────────

_CANDIDATE_FILE_RE = re.compile(r'^\d{3}\.png$')
_WORDS_META = _WORDS_META_PATH


def _safe_glyph_filename(phrase: str) -> str:
    name = phrase.replace(" ", "_").replace(":", "colon").replace(".", "dot")
    return re.sub(r"[^\w'-]", "", name) or "symbol"


def _save_glyph_from_png(phrase: str, png_bytes: bytes, source: str = "learn_word_glyphs") -> None:
    with open(_WORDS_META) as f:
        meta = json.load(f)
    # "(Bounty" and "Bounty" both come out as Bounty.png: number the newcomer.
    taken = {info["file"] for p, info in meta.items() if p != phrase}
    base = safe_name = _safe_glyph_filename(phrase)
    n = 2
    while f"words/{safe_name}.png" in taken:
        safe_name = f"{base}_{n}"
        n += 1
    out_dir = _FONT_WORDS_DIR
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{safe_name}.png").write_bytes(png_bytes)

    arr = np.frombuffer(png_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    h, w = (img.shape[:2] if img is not None else (11, 0))

    meta[phrase] = {
        "file":           f"words/{safe_name}.png",
        "width":          w,
        "height":         h,
        "source":         source,
        "auto_generated": source == "learn_word_glyphs",
        "left_pad":       1,
        "right_pad":      1,
    }
    with open(_WORDS_META, "w") as f:
        json.dump(meta, f, indent=2)


def _encode_uri_component(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


@app.get("/api/videos/{name}/word-glyphs-candidates")
def get_word_glyphs_candidates(name: str) -> list:
    """Words found by the OCR sample that still need a yes or no."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    manifest_path = _output_dir(name) / "_word_glyphs" / "candidates.json"
    if not manifest_path.exists() or (manifest_path.parent / "approved.json").exists():
        return []
    with open(manifest_path) as f:
        items = json.load(f)
    known = _read_json(_WORDS_META)   # may have been learned from another video since
    encoded = _encode_uri_component(name)
    return [
        {
            "phrase":    item["phrase"],
            "image_url": f"/api/videos/{encoded}/word-glyphs-candidates/{item['file']}",
        }
        for item in items if item["phrase"] not in known
    ]


@app.get("/api/videos/{name}/word-glyphs-candidates/{filename}")
def get_word_glyph_candidate_image(name: str, filename: str) -> Response:
    if not _CANDIDATE_FILE_RE.match(filename):
        raise HTTPException(status_code=404, detail="invalid filename")
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "_word_glyphs" / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="file not found")
    return Response(content=path.read_bytes(), media_type="image/png")


class WordGlyphsConfirmBody(BaseModel):
    approved: list[str]


@app.post("/api/videos/{name}/word-glyphs-confirm")
def confirm_word_glyphs(name: str, body: WordGlyphsConfirmBody) -> dict:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    staging_dir = _output_dir(name) / "_word_glyphs"
    manifest_path = staging_dir / "candidates.json"
    if not manifest_path.exists():
        raise HTTPException(status_code=404, detail="no candidates — run the scan first")
    with open(manifest_path) as f:
        items = json.load(f)
    phrase_to_file = {item["phrase"]: item["file"] for item in items}

    saved = 0
    for phrase in body.approved:
        png_path = staging_dir / phrase_to_file[phrase]
        if phrase not in phrase_to_file or not png_path.exists():
            continue
        _save_glyph_from_png(phrase, png_path.read_bytes())
        saved += 1

    _write_json(staging_dir / "approved.json", body.approved)
    return {"saved": saved}


@app.get("/api/videos/{name}/frame-skips")
def get_frame_skips(name: str) -> list:
    """Per region: frames harvested, and the ones that share no lines with the last."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return frame_skips.build(name)


# ── OCR sample diagnostic ────────────────────────────────────────────────────

_OCR_SAMPLE_FILE_RE = re.compile(r'^\d{2}_frame\.png$')


@app.get("/api/videos/{name}/ocr-sample")
def ocr_sample_results(name: str) -> list:
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    results_path = _output_dir(name) / "_ocr_sample" / "results.json"
    if not results_path.exists():
        return []
    with open(results_path) as f:
        results = json.load(f)
    encoded = _encode_uri_component(name)
    for r in results:
        # The file name is reused by every sample; the frame number keeps browsers
        # from showing the previous one's image.
        r["frame_image_url"] = f"/api/videos/{encoded}/ocr-sample/{r['frame_image']}?frame={r['frame_no']}"
    return results


@app.get("/api/videos/{name}/ocr-sample/{filename}")
def ocr_sample_image(name: str, filename: str) -> Response:
    if not _OCR_SAMPLE_FILE_RE.match(filename):
        raise HTTPException(status_code=404)
    path = _output_dir(name) / "_ocr_sample" / filename
    if not path.exists():
        raise HTTPException(status_code=404)
    return Response(content=path.read_bytes(), media_type="image/png")


@app.post("/api/videos/{name}/ocr-sample/reread")
def reread_ocr_sample(name: str) -> list:
    """Read the sampled frames again with the word glyphs as they are now."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    if tasks.running_task_id(name, "ocr_sample"):
        raise HTTPException(status_code=409, detail="The OCR sample is running. Try again when it is done.")
    try:
        ocr_sample.reread(Path(name).stem)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ocr_sample_results(name)


class NewWordGlyph(BaseModel):
    phrase:   str
    frame_no: int
    y:        int
    x_start:  int
    x_end:    int


@app.post("/api/videos/{name}/word-glyphs")
def create_word_glyph(name: str, body: NewWordGlyph) -> dict:
    """Save a piece of a sampled line as a word glyph, for every video."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    phrase = " ".join(body.phrase.split())
    if not phrase:
        raise HTTPException(status_code=400, detail="Type the text this glyph stands for.")
    if phrase in _read_json(_WORDS_META):
        raise HTTPException(status_code=409, detail=f"There is already a word glyph for “{phrase}”.")
    try:
        img = ocr_sample.cut_glyph(Path(name).stem, body.frame_no, body.y, body.x_start, body.x_end)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _save_glyph_from_png(phrase, cv2.imencode(".png", img)[1].tobytes(), source="ocr_sample")
    return {"phrase": phrase}


# ── Word glyph discovery / blacklist ─────────────────────────────────────────


@app.get("/api/font-template/words/{filename}")
def get_word_glyph_image(filename: str) -> Response:
    """Serve a word glyph PNG from font_template/words/ for the UI."""
    if "/" in filename or ".." in filename or not filename.endswith(".png"):
        raise HTTPException(status_code=404, detail="invalid filename")
    path = _FONT_WORDS_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="not found")
    return Response(content=path.read_bytes(), media_type="image/png")


@app.get("/api/videos/{name}/ocr-glyph-matches")
def ocr_glyph_matches(name: str) -> dict:
    """Return matched_glyphs.json and blacklist.json for the Glyph Filter UI.

    Response: {"matched": [{"phrase": str, "image_url": str|null}], "blacklisted": [str]}
    """
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    out_dir = _output_dir(name)

    matched_path   = out_dir / "_ocr_sample" / "matched_glyphs.json"
    blacklist_path = out_dir / "_word_glyphs" / "blacklist.json"

    # matched_glyphs.json is [{phrase, score}, ...] sorted by score desc
    matched_raw: list[dict] = json.loads(matched_path.read_text()) if matched_path.exists() else []
    blacklisted: list[str]  = json.loads(blacklist_path.read_text()) if blacklist_path.exists() else []

    words_meta = json.loads(_WORDS_META_PATH.read_text()) if _WORDS_META_PATH.exists() else {}
    matched = []
    for entry in matched_raw:
        phrase = entry["phrase"]
        score  = entry.get("score", 0.0)
        info   = words_meta.get(phrase, {})
        img_name = Path(info["file"]).name if info.get("file") else None
        matched.append({
            "phrase":    phrase,
            "score":     score,
            "image_url": f"/api/font-template/words/{img_name}" if img_name else None,
        })
    return {"matched": matched, "blacklisted": blacklisted}


class GlyphBlacklistBody(BaseModel):
    blacklisted: list[str]


@app.put("/api/videos/{name}/ocr-glyph-blacklist")
def put_glyph_blacklist(name: str, body: GlyphBlacklistBody) -> dict:
    """Save the per-video word glyph blacklist."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    path = _output_dir(name) / "_word_glyphs" / "blacklist.json"
    _write_json(path, sorted(set(body.blacklisted)))
    return {"blacklisted": sorted(set(body.blacklisted))}



# ── Weapons + proficiency ─────────────────────────────────────────────────────

def _load_weapons() -> list[dict]:
    """All weapons (objectclass=Weapons) that carry a proficiency table."""
    global _weapons_cache
    if _weapons_cache is None:
        items = json.loads(_ITEMS_PATH.read_text())
        _weapons_cache = [
            {"name": it["name"], "proficiency": it["proficiency"]}
            for it in items
            if it.get("objectclass") == "Weapons" and it.get("proficiency") is not None
        ]
    return _weapons_cache


@app.get("/api/weapons")
def list_weapons() -> list:
    """Return all weapons (objectclass=Weapons) that have a proficiency table."""
    return _load_weapons()


@app.get("/api/videos/{name}/equipment")
def get_equipment(name: str) -> dict:
    """What the player wore mid-video; ``found`` is false until that was read."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    return _read_json(_output_dir(name) / "equipment.json") or {"found": False, "slots": {}}


# ── Weapon Proficiency detection → canonical build values ─────────────────────

# Below this fuzzy-match ratio the weapon is treated as unresolved, not guessed.
_PROF_WEAPON_MIN = 0.55

# Misreadings that spell-checking against _perk_vocabulary can't put right.
_PERK_FIXES = {"cham e": "chance", "ahave": "above"}


def _norm_prof(s: str) -> str:
    """Normalise proficiency text for fuzzy comparison: lowercase, keep only
    alphanumerics + '%' + spaces (drops the leading '+' the OCR never sees and
    any stray punctuation), collapse whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9% ]", "", s.lower())).strip()


def _best_match(query: str, choices: list, key) -> tuple[float, object]:
    q = _norm_prof(query)
    best_ratio, best_choice = 0.0, None
    for c in choices:
        r = SequenceMatcher(None, q, _norm_prof(key(c))).ratio()
        if r > best_ratio:
            best_ratio, best_choice = r, c
    return best_ratio, best_choice


@functools.cache
def _spell_names() -> list[str]:
    if not paths.SPELLS_JSON.exists():
        return []
    return [sp["name"] for sp in json.loads(paths.SPELLS_JSON.read_text()) if sp.get("name")]


@functools.cache
def _perk_vocabulary() -> frozenset[str]:
    """Every word used by a listed perk or a spell name, lowercase."""
    texts = [p["text"] for w in _load_weapons() for tier in w["proficiency"] for p in tier]
    return frozenset(re.findall(r"[a-z']+", " ".join(texts + _spell_names()).lower()))


def _clean_perk(text: str) -> str:
    """Put an OCR'd perk right: '1% critical hit cham e' → '+1% critical hit chance'."""
    for wrong, right in _PERK_FIXES.items():
        text = text.replace(wrong, right)
    vocab = _perk_vocabulary()

    def _word(m: re.Match) -> str:
        w = m[0]
        if w.lower() in vocab:
            return w
        return next(iter(get_close_matches(w.lower(), vocab, 1, 0.75)), w)

    text = re.sub(r"[A-Za-z']+", _word, text)
    for spell in _spell_names():
        if " " in spell:
            text = re.sub(rf"\b{re.escape(spell)}\b", spell, text, flags=re.IGNORECASE)
    return "+" + text.lstrip("+ ")


def _perk_key(text: str) -> list[str | float]:
    """What two wordings of one perk share: '+5%' and '5.00%' are the same, and
    the wiki writes "critical extra hit chance" where the game has no "extra"."""
    return [float(t.rstrip("%")) if t[0].isdigit() else t
            for t in re.findall(r"\d+(?:\.\d+)?%?|[a-z']+", text.lower()) if t != "extra"]


def _resolve_proficiency(reading: dict) -> dict:
    """Map a raw OCR reading {weapon, perks:[{column,text}]} to canonical build
    values: the matched weapon name and perks as 'T{tier}:{text}' (the exact
    format WeaponProficiency.svelte stores). Columns map 1:1 to tiers.

    The game lets a perk be swapped for one the weapon doesn't list. Only the
    same words and numbers count as a listed perk, since a swapped one can differ
    in a single word; anything else is passed on as read, with ``swapped`` set."""
    weapons = _load_weapons()
    wr, wmatch = _best_match(reading.get("weapon", ""), weapons, key=lambda w: w["name"])
    if wmatch is None or wr < _PROF_WEAPON_MIN:
        return {"weapon": "", "weapon_ratio": round(wr, 3), "perks": [], "perk_matches": []}

    tiers = wmatch["proficiency"]
    matches: list[dict] = []
    for perk in reading.get("perks", []):
        col = perk["column"]
        if col >= len(tiers):
            continue
        text = _clean_perk(perk["text"])
        listed = next((p["text"] for p in tiers[col]
                       if _perk_key(p["text"]) == _perk_key(text)), None)
        matches.append({"column": col, "text": listed or text, "swapped": listed is None,
                        "ocr": perk["text"]})
    return {"weapon": wmatch["name"], "weapon_ratio": round(wr, 3),
            "perks": [f"T{m['column']}:{m['text']}" for m in matches], "perk_matches": matches}


@app.get("/api/videos/{name}/proficiency")
def get_proficiency(name: str) -> dict:
    """Serve the Weapon Proficiency detection for a video, resolved to canonical
    build values ready to pre-fill the Build section. Returns detected=false
    when extract_proficiency.py has not produced a reading."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    data = _read_json(_output_dir(name) / "proficiency.json")
    selected = data.get("selected") if isinstance(data, dict) else None
    if not selected:
        return {"detected": False}
    resolved = _resolve_proficiency(selected)
    return {
        "detected": True,
        "weapon": resolved["weapon"],
        "perks": resolved["perks"],
        "raw": {"weapon": selected.get("weapon", ""), "perks": selected.get("perks", [])},
        "matches": resolved["perk_matches"],
        "weapon_ratio": resolved["weapon_ratio"],
        "event_count": len(data.get("events", [])),
    }


# ── Creatures (Hunt Planner) ──────────────────────────────────────────────────

@app.get("/api/creatures")
def search_creatures(q: str = "", limit: int = 20) -> list:
    """Search the committed creature list by name substring (case-insensitive).

    Backed by creatures.json (regenerate with scripts/fetch_creatures.py).
    Each record carries HP, exp, a sprite URL and the 7 elemental modifiers
    as percentages (100 = neutral, 0 = immune, null = unknown).
    """
    query = q.strip().lower()
    if len(query) < 2:
        return []
    matches = [c for c in _load_creatures() if query in c["name"].lower()]
    # Prefer names that start with the query, then alphabetical
    matches.sort(key=lambda c: (not c["name"].lower().startswith(query), c["name"].lower()))
    return matches[:limit]


def _load_creatures() -> list[dict]:
    global _creatures_cache
    if _creatures_cache is None:
        _creatures_cache = json.loads(_CREATURES_PATH.read_text()) if _CREATURES_PATH.exists() else []
    return _creatures_cache


class ResolveCreaturesBody(BaseModel):
    names: list[str]


@app.post("/api/creatures/resolve")
def resolve_creatures(body: ResolveCreaturesBody) -> list:
    """Return full creature records for exact (case-insensitive) names, in order.

    Used by the Hunt Planner to hydrate a saved preset back into the table.
    Unknown names are skipped.
    """
    by_name = {c["name"].lower(): c for c in _load_creatures()}
    return [by_name[n.lower()] for n in body.names if n.lower() in by_name]


# ── Hunting places + hunt presets (Hunt Planner) ──────────────────────────────

@app.get("/api/hunting-places")
def list_hunting_places() -> list:
    """Committed list of hunting places (regenerate with scripts/fetch_hunting_places.py)."""
    global _hunting_places_cache
    if _hunting_places_cache is None:
        _hunting_places_cache = (
            json.loads(_HUNTING_PLACES_PATH.read_text()) if _HUNTING_PLACES_PATH.exists() else []
        )
    return _hunting_places_cache


class HuntPresetCreature(BaseModel):
    name:  str
    count: int = 1


class HuntPreset(BaseModel):
    name:          str
    hunting_place: str | None = None
    creatures:     list[HuntPresetCreature]


def _load_presets() -> list[dict]:
    data = _read_json(_HUNT_PRESETS_PATH)
    return data if isinstance(data, list) else []


@app.get("/api/hunt-presets")
def list_hunt_presets() -> list:
    return _load_presets()


@app.put("/api/hunt-presets")
def save_hunt_preset(body: HuntPreset) -> list:
    """Create or overwrite a preset (keyed by name), returning the full list."""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="preset name is required")
    presets = [p for p in _load_presets() if p.get("name", "").lower() != name.lower()]
    presets.append(body.model_dump())
    presets.sort(key=lambda p: p["name"].lower())
    _write_json(_HUNT_PRESETS_PATH, presets)
    return presets


@app.delete("/api/hunt-presets/{name}")
def delete_hunt_preset(name: str) -> list:
    presets = [p for p in _load_presets() if p.get("name", "").lower() != name.lower()]
    _write_json(_HUNT_PRESETS_PATH, presets)
    return presets


# ── Charm planner (Hunt Planner) ──────────────────────────────────────────────

class CharmSettings(BaseModel):
    tiers:    dict[str, Literal[1, 2, 3]] = {}
    level:    int | None = Field(None, ge=1)
    max_hp:   int | None = Field(None, ge=1)
    max_mana: int | None = Field(None, ge=1)


@app.get("/api/charms")
def list_charm_characters() -> list[str]:
    """Characters with recordings to plan from, most recorded first."""
    return charm_planner.characters()


@app.get("/api/charms/{player}")
def get_charms(player: str) -> dict:
    """The charms a character has unlocked. They hold for every hunt."""
    return charm_planner.load_settings(player)


@app.put("/api/charms/{player}")
def put_charms(player: str, body: CharmSettings) -> dict:
    if unknown := sorted(set(body.tiers) - set(charm_planner.CHARMS)):
        raise HTTPException(status_code=400, detail=f"unknown charm: {', '.join(unknown)}")
    return charm_planner.save_settings(player, body.model_dump())


class CharmPlanBody(BaseModel):
    player:    str
    creatures: list[HuntPresetCreature]


@app.post("/api/charm-plan")
def get_charm_plan(body: CharmPlanBody) -> dict:
    """Which unlocked charm belongs on which creature of a planned hunt."""
    return charm_planner.build_plan(body.player, {c.name: c.count for c in body.creatures})


# ── Inline calibration (replaces the iframe/8765 approach) ────────────────────

@app.get("/api/videos/{name}/calibrate-detect")
def calibrate_detect(name: str) -> dict:
    """Extract the calibration frame and auto-detect chat regions.
    Returns frame dimensions and detected regions in original frame coordinates.
    This is a sync endpoint; FastAPI runs it in a thread pool automatically.
    """
    from tibiai.pipeline.calibrate import auto_detect  # noqa: PLC0415

    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    video_path = videos_meta.VIDEOS_DIR / name
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise HTTPException(status_code=500, detail="could not open video")
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * 2 / 3))
        ok, frame = cap.read()
        if not ok:
            raise HTTPException(status_code=500, detail="could not read frame")
    finally:
        cap.release()

    fh, fw = frame.shape[:2]
    try:
        regions = auto_detect(frame)
    except ValueError:
        mid = fw // 2
        y0 = fh // 2
        regions = {
            "local_chat": {"x": 0,   "y": y0, "w": mid,      "h": fh - y0},
            "server_log": {"x": mid, "y": y0, "w": fw - mid, "h": fh - y0},
        }
    return {"frame_w": fw, "frame_h": fh, "regions": regions}


class CalibrateConfirmBody(BaseModel):
    local_chat: dict
    server_log: dict


@app.post("/api/videos/{name}/calibrate-confirm")
async def calibrate_confirm(name: str, body: CalibrateConfirmBody) -> dict:
    """Save confirmed regions to calibration.json and start post-calibration task."""
    if videos_meta.get_video(name) is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    cal_path = _output_dir(name) / "_calibration" / "calibration.json"
    cal_path.parent.mkdir(parents=True, exist_ok=True)
    _write_json(cal_path, {"local_chat": body.local_chat, "server_log": body.server_log})
    try:
        task = await tasks.start_task(name, "calibrate", extra_args=["--post-calibration"])
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": task.task_id, "status": task.status}


# Serve pipeline output files (debug frames, calibration images, etc.).
# Mounted last so all API routes above take priority.
class RevalidateStaticFiles(StaticFiles):
    """StaticFiles that forces browser revalidation.

    Output files are regenerated on pipeline re-runs, so we must not let the
    browser serve a stale cached copy. 'no-cache' still allows caching but
    requires the browser to revalidate via ETag/If-None-Match on every load,
    yielding a cheap 304 when unchanged and fresh content when regenerated.
    """
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/api/output", RevalidateStaticFiles(directory=str(OUTPUT_ROOT)), name="output_files")
