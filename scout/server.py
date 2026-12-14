"""Web API and demo UI. Run with `uvicorn scout.server:app`.

POST /api/runs                 start a run, stream progress as NDJSON
POST /api/runs/{id}/resume     answer a pause, keep streaming
GET  /api/runs/{id}/brief.md   download the brief
GET  /api/runs/{id}/brief.json
GET  /api/runs/{id}/postings   the postings each fact points to
"""

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .session import Scout
from .state import ScoutContext

WEB = Path(__file__).parent / "web"

app = FastAPI(title="Talent Market Scout")
scout = Scout()


class StartRun(BaseModel):
    request: str = Field(min_length=2, max_length=300)
    user_id: str = Field(default="default", max_length=64)
    review_plan: bool = True


class Resume(BaseModel):
    value: Any
    user_id: str = Field(default="default", max_length=64)
    review_plan: bool = True


def stream(events, thread_id: str) -> StreamingResponse:
    def lines():
        yield json.dumps({"type": "thread", "thread_id": thread_id}) + "\n"
        for event in events:
            yield json.dumps(event, default=str) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/runs")
def start(body: StartRun):
    thread_id = str(uuid.uuid4())
    context = ScoutContext(user_id=body.user_id, review_plan=body.review_plan)
    return stream(scout.run(thread_id, request=body.request, context=context), thread_id)


@app.post("/api/runs/{thread_id}/resume")
def resume(thread_id: str, body: Resume):
    context = ScoutContext(user_id=body.user_id, review_plan=body.review_plan)
    return stream(scout.run(thread_id, resume=body.value, context=context), thread_id)


@app.get("/api/runs/{thread_id}/brief.{fmt}")
def download(thread_id: str, fmt: str):
    values = scout.values(thread_id)
    if "brief" not in values or fmt not in ("md", "json"):
        raise HTTPException(404, "No finished brief for this run")
    headers = {"Content-Disposition": f'attachment; filename="brief-{thread_id[:8]}.{fmt}"'}
    if fmt == "md":
        return PlainTextResponse(values["markdown"], headers=headers, media_type="text/markdown")
    body = values["brief"].model_dump_json(indent=2)
    return PlainTextResponse(body, headers=headers, media_type="application/json")


@app.get("/api/runs/{thread_id}/postings")
def postings(thread_id: str):
    """The postings behind the brief, so every fact can be traced to real ads."""
    found = scout.values(thread_id).get("postings", {})
    return {
        p.id: {
            "title": p.title,
            "company": p.company,
            "location": p.location,
            "url": p.url,
            "source": "Google Jobs" if p.source == "jsearch" else "Adzuna",
        }
        for p in found.values()
    }


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")
