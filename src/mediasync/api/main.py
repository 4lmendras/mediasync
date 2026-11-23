import os
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from mediasync.core.contracts import CreateJob
from mediasync.core.models import DecisionKind, ReviewDecision
from mediasync.database.repository import SQLiteJobRepository

ROOT = Path(__file__).resolve().parents[1]
DB_URL = os.getenv("MEDIASYNC_DB", "var/data/mediasync.sqlite3")
if DB_URL.startswith("sqlite:///"):
    DB_URL = DB_URL.removeprefix("sqlite:///")
repo = SQLiteJobRepository(DB_URL)
app = FastAPI(title="MediaSync", version="0.1.0")
templates = Jinja2Templates(directory=str(ROOT / "web" / "templates"))
app.mount("/static", StaticFiles(directory=str(ROOT / "web" / "static")), name="static")


class BatchItem(BaseModel):
    reference_path: str
    secondary_path: str


@app.get("/health")
def health():
    return {"status": "ok", "processing_enabled": False}


@app.get("/api/jobs")
def list_jobs():
    return [j.__dict__ | {"state": j.state.value} for j in repo.list()]


@app.post("/api/jobs", status_code=201)
def create_job(reference_path: str, secondary_path: str):
    # Paths are metadata only in this scaffold; no path is opened or validated here.
    job = repo.create(CreateJob(reference_path, secondary_path))
    return {"id": job.id, "state": job.state.value}


@app.post("/api/batches", status_code=201)
def create_batch(items: list[BatchItem], label: str = ""):
    if not items:
        raise HTTPException(422, "batch must contain at least one item")
    batch_id, jobs = repo.create_batch([CreateJob(**item.model_dump()) for item in items], label)
    return {"batch_id": batch_id, "jobs": [{"id": j.id, "state": j.state.value} for j in jobs]}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    return templates.TemplateResponse(request, "index.html", {"jobs": repo.list()})


@app.post("/jobs")
def create_job_form(reference_path: str = Form(...), secondary_path: str = Form(...)):
    repo.create(CreateJob(reference_path.strip(), secondary_path.strip()))
    return RedirectResponse("/", status_code=303)


@app.post("/jobs/{job_id}/decision")
def submit_decision(job_id: str, decision: str = Form(...), note: str = Form("")):
    try:
        kind = DecisionKind(decision)
        repo.decide(job_id, ReviewDecision(job_id=job_id, kind=kind, note=note.strip()))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/", status_code=303)
