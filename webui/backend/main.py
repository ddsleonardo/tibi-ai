"""
FastAPI entry point for the tibi-ai web UI.

Run with:
    uvicorn webui.backend.main:app --reload --port 8000
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import pipeline_state, videos_meta

app = FastAPI(title="tibi-ai webui")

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
    out = []
    for v in videos_meta.list_videos():
        v["status"] = pipeline_state.all_step_statuses(v["name"])
        out.append(v)
    return out


@app.get("/api/videos/{name}")
def get_video(name: str) -> dict:
    rec = videos_meta.get_video(name)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    rec["status"] = pipeline_state.all_step_statuses(name)
    return rec


@app.get("/api/steps")
def list_steps() -> list[str]:
    """Canonical step order for the UI."""
    return pipeline_state.STEP_ORDER


@app.put("/api/videos/{name}/tags")
def update_tags(name: str, body: TagsUpdate) -> dict:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        return videos_meta.update_meta(name, updates)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"video not found: {name}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
