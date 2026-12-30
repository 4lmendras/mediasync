import hmac
import json
import logging
import os
from urllib.parse import urlsplit
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from mediasync.core.contracts import CreateJob
from mediasync.core.models import DecisionKind, ReviewDecision
from mediasync.database.repository import SQLiteJobRepository
from mediasync.integrations.arr_catalog import sync_instance
from mediasync.integrations.arr_credentials import decrypt_secret, encrypt_secret

logging.basicConfig(
    level=os.getenv("MEDIASYNC_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger().setLevel(os.getenv("MEDIASYNC_LOG_LEVEL", "INFO").upper())
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
DB_URL = os.getenv("MEDIASYNC_DB", "var/data/mediasync.sqlite3")
if DB_URL.startswith("sqlite:///"):
    DB_URL = DB_URL.removeprefix("sqlite:///")
repo = SQLiteJobRepository(DB_URL)
app = FastAPI(title="MediaSync", version="0.1.0")
templates = Jinja2Templates(directory=str(ROOT / "web" / "templates"))
app.mount("/static", StaticFiles(directory=str(ROOT / "web" / "static")), name="static")
settings_basic = HTTPBasic(auto_error=False)
ARR_INSTANCES = ("radarr:library", "radarr:upgrade", "sonarr:library", "sonarr:upgrade")


def require_settings_access(credentials: HTTPBasicCredentials | None = Depends(settings_basic)):
    expected = os.getenv("MEDIASYNC_SETTINGS_PASSWORD", "")
    if not expected:
        raise HTTPException(503, "Set MEDIASYNC_SETTINGS_PASSWORD to enable settings")
    if not credentials or not hmac.compare_digest(credentials.password, expected):
        raise HTTPException(401, "Settings authentication required", headers={"WWW-Authenticate": "Basic"})
    return True


def _catalog_view():
    catalog, sync_status = repo.get_catalog()
    movies = {}
    series = {}
    for item in catalog.get("movie", []):
        group = movies.setdefault(item["media_key"], {"media_key": item["media_key"], "title": item.get("title"), "year": item.get("year"), "library": None, "upgrade": None})
        group[item["instance_key"].rsplit(":", 1)[-1]] = item
    for item in catalog.get("series", []):
        group = series.setdefault(item["media_key"], {"media_key": item["media_key"], "title": item.get("title"), "year": item.get("year"), "library": None, "upgrade": None, "episodes": {}})
        group[item["instance_key"].rsplit(":", 1)[-1]] = item
    for item in catalog.get("episode", []):
        parent = series.setdefault(item["parent_key"], {"media_key": item["parent_key"], "title": item.get("series_title"), "year": None, "library": None, "upgrade": None, "episodes": {}})
        episode = parent["episodes"].setdefault(item["media_key"], {"media_key": item["media_key"], "title": item.get("title"), "season_number": item.get("season_number"), "episode_number": item.get("episode_number"), "library": None, "upgrade": None})
        episode[item["instance_key"].rsplit(":", 1)[-1]] = item
    for group in series.values():
        for episode in group["episodes"].values():
            episode["pair_available"] = bool(episode.get("library") and episode.get("upgrade") and episode["library"].get("has_file") and episode["upgrade"].get("has_file"))
        group["episodes"] = sorted(group["episodes"].values(), key=lambda e: (e.get("season_number") or 0, e.get("episode_number") or 0))
        group["pair_available"] = any(episode["pair_available"] for episode in group["episodes"])
    movies = list(movies.values())
    series = list(series.values())
    for item in movies:
        item["pair_available"] = bool(item.get("library") and item.get("upgrade") and item["library"].get("has_file") and item["upgrade"].get("has_file"))
    latest_validation = {}
    for validation in repo.list_pair_validations(200):
        latest_validation.setdefault(validation["media_key"], validation["state"])
    for item in movies:
        item["validation_state"] = latest_validation.get(item["media_key"])
    for show in series:
        for episode in show["episodes"]:
            episode["validation_state"] = latest_validation.get(episode["media_key"])
    return sorted(movies, key=lambda x: (x.get("title") or "").casefold()), sorted(series, key=lambda x: (x.get("title") or "").casefold()), sync_status


def _overview_data():
    movies, series, sync_status = _catalog_view()
    catalog, _ = repo.get_catalog()
    configured = {row["instance_key"]: row for row in repo.list_arr_services()}
    sync_by_key = {row["instance_key"]: row for row in sync_status}
    instance_cards = []
    for key in ARR_INSTANCES:
        app_name, role = key.split(":", 1)
        if app_name == "radarr":
            records = [item for item in catalog.get("movie", []) if item["instance_key"] == key]
            file_count = sum(bool(item.get("has_file")) for item in records)
            item_label = "películas"
        else:
            records = [item for item in catalog.get("episode", []) if item["instance_key"] == key]
            file_count = sum(bool(item.get("has_file")) for item in records)
            item_label = "episodios"
        service = configured.get(key, {})
        instance_cards.append({
            "key": key, "app": app_name, "role": role,
            "configured": bool(service.get("base_url") and service.get("api_key_ciphertext")),
            "state": sync_by_key.get(key, {}).get("state", "not_synced"),
            "synced_at": sync_by_key.get(key, {}).get("synced_at"),
            "message": sync_by_key.get(key, {}).get("message", ""),
            "item_count": len(records), "file_count": file_count, "item_label": item_label,
        })
    validations = repo.list_pair_validations(10)
    for validation in validations:
        validation["events"] = repo.list_pair_validation_events(validation["id"])
    pending_count = repo.count_active_pair_validations()
    episode_count = sum(len(show["episodes"]) for show in series)
    paired_episode_count = sum(ep["pair_available"] for show in series for ep in show["episodes"])
    return {
        "movies": movies, "series": series, "sync_status": sync_status,
        "instances": instance_cards, "validations": validations,
        "summary": {
            "movies": len(movies), "series": len(series), "episodes": episode_count,
            "files": sum(card["file_count"] for card in instance_cards),
            "paired_movies": sum(movie["pair_available"] for movie in movies),
            "paired_episodes": paired_episode_count, "pending_validations": pending_count,
        },
    }


class BatchItem(BaseModel):
    reference_path: str
    secondary_path: str


class PairValidationDecision(BaseModel):
    decision: str
    note: str = ""


class PairAudioTrackSelection(BaseModel):
    stream_index: int


@app.get("/health")
def health():
    return {"status": "ok", "processing_enabled": False}


@app.post("/integrations/{source_app}/{source_role}/{token}", status_code=202)
async def receive_arr_webhook(source_app: str, source_role: str, token: str, request: Request):
    """Accept and persist Arr notification payloads without opening media files."""
    if source_app not in {"radarr", "sonarr"} or source_role not in {"library", "upgrade"}:
        logger.error("[ERROR] Rejected webhook with unsupported source app/role.")
        raise HTTPException(404, "not found")
    expected = os.getenv(f"MEDIASYNC_WEBHOOK_{source_role.upper()}_TOKEN", "")
    if not expected or not hmac.compare_digest(token, expected):
        logger.error("[ERROR] Rejected webhook authentication for %s:%s.", source_app, source_role)
        raise HTTPException(404, "not found")
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > 1_048_576:
        logger.error("[ERROR] Rejected oversized webhook: app=%s role=%s content_length=%s.", source_app, source_role, content_length)
        raise HTTPException(413, "payload too large")
    raw = await request.body()
    if len(raw) > 1_048_576:
        logger.error("[ERROR] Rejected oversized webhook body: app=%s role=%s bytes=%s.", source_app, source_role, len(raw))
        raise HTTPException(413, "payload too large")
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.error("[ERROR] Rejected malformed webhook JSON: app=%s role=%s.", source_app, source_role)
        raise HTTPException(400, "expected a JSON payload") from exc
    if not isinstance(payload, dict):
        logger.error("[ERROR] Rejected non-object webhook payload: app=%s role=%s.", source_app, source_role)
        raise HTTPException(422, "expected a JSON object")
    result = repo.record_arr_webhook(source_app, source_role, payload)
    logger.info("[INFO] Webhook received: app=%s role=%s duplicate=%s.", source_app, source_role, result.get("duplicate", False))
    logger.debug("[DEBUG] Webhook event persisted: app=%s role=%s event_type=%s.", source_app, source_role, payload.get("eventType", "unknown"))
    return {"status": "accepted", **result}


@app.get("/api/integrations/sources")
def list_arr_sources(limit: int = 100):
    return repo.list_arr_media_sources(limit)


@app.get("/api/integrations/pairs")
def list_arr_media_pairs():
    return repo.list_arr_media_pairs()


@app.post("/api/integrations/pairs/{media_key}/validate", status_code=202)
def request_pair_validation(media_key: str):
    try:
        result = repo.create_pair_validation(media_key)
        logger.info("[INFO] Prevalidation requested: id=%s state=%s duplicate=%s.", result.get("id"), result.get("state"), result.get("duplicate", False))
        return result
    except ValueError as exc:
        logger.error("[ERROR] Could not request prevalidation for media_key=%s: %s", media_key, exc)
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/integrations/validations")
def list_pair_validations(limit: int = 100):
    return repo.list_pair_validations(limit)


@app.post("/api/integrations/validations/{validation_id}/reinspect")
def reinspect_pair_validation_api(validation_id: int):
    try:
        result = repo.requeue_pair_validation_inspection(validation_id)
        logger.info("[INFO] Queued validation for fresh track inspection: validation_id=%s.", validation_id)
        return result
    except ValueError as exc:
        logger.error("[ERROR] Could not queue validation reinspect: validation_id=%s reason=%s.", validation_id, exc)
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/integrations/validations/{validation_id}/audio-track")
def select_pair_audio_track_api(validation_id: int, request: PairAudioTrackSelection):
    if not repo.get_pair_validation(validation_id):
        raise HTTPException(404, "validation not found")
    try:
        result = repo.select_pair_validation_audio_track(validation_id, request.stream_index)
        logger.info("[INFO] Library audio track selected: validation_id=%s stream_index=%s; RedSync plan queued.", validation_id, request.stream_index)
        return result
    except ValueError as exc:
        logger.error("[ERROR] Audio track selection rejected: validation_id=%s stream_index=%s reason=%s.", validation_id, request.stream_index, exc)
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/integrations/validations/{validation_id}")
def get_pair_validation(validation_id: int):
    validation = repo.get_pair_validation(validation_id)
    if not validation:
        raise HTTPException(404, "validation not found")
    validation["events"] = repo.list_pair_validation_events(validation_id)
    return validation


@app.post("/api/integrations/validations/{validation_id}/decision")
def decide_pair_validation_api(validation_id: int, request: PairValidationDecision):
    if request.decision not in {"approve_sync", "approve_replace", "reject"}:
        raise HTTPException(422, "unsupported validation decision")
    if request.decision == "approve_replace" and os.getenv("MEDIASYNC_REPLACE_ENABLED", "false").lower() != "true":
        raise HTTPException(409, "library replacement is disabled")
    if not repo.get_pair_validation(validation_id):
        raise HTTPException(404, "validation not found")
    try:
        result = repo.decide_pair_validation(validation_id, request.decision, request.note)
        logger.info("[INFO] Validation decision recorded: id=%s decision=%s state=%s.", validation_id, request.decision, result.get("state"))
        return result
    except ValueError as exc:
        logger.error("[ERROR] Invalid decision for validation id=%s decision=%s: %s", validation_id, request.decision, exc)
        raise HTTPException(409, str(exc)) from exc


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


@app.get("/partials/validations", response_class=HTMLResponse)
def validation_fragment(request: Request):
    validations = repo.list_pair_validations(10)
    for validation in validations:
        validation["events"] = repo.list_pair_validation_events(validation["id"])
    return templates.TemplateResponse(request, "_validations.html", {
        "validations": validations,
        "replace_enabled": os.getenv("MEDIASYNC_REPLACE_ENABLED", "false").lower() == "true",
    }, headers={"Cache-Control": "no-store", "X-Pending-Validations": str(repo.count_active_pair_validations())})


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    context = _overview_data()
    context["notice"] = request.query_params.get("notice", "")
    context["replace_enabled"] = os.getenv("MEDIASYNC_REPLACE_ENABLED", "false").lower() == "true"
    return templates.TemplateResponse(request, "index.html", context)


@app.get("/radarr", response_class=HTMLResponse)
def radarr_library(request: Request):
    movies, _, sync_status = _catalog_view()
    return templates.TemplateResponse(request, "radarr.html", {
        "movies": movies, "instances": [r for r in sync_status if r["instance_key"].startswith("radarr:")],
        "validations": [v for v in repo.list_pair_validations(100) if v["media_key"].startswith("movie:")],
        "notice": request.query_params.get("notice", ""),
    })


@app.get("/sonarr", response_class=HTMLResponse)
def sonarr_library(request: Request):
    _, series, sync_status = _catalog_view()
    return templates.TemplateResponse(request, "sonarr.html", {
        "series": series, "instances": [r for r in sync_status if r["instance_key"].startswith("sonarr:")],
        "validations": [v for v in repo.list_pair_validations(200) if v["media_key"].startswith("episode:")],
        "notice": request.query_params.get("notice", ""),
    })


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, _authorized=Depends(require_settings_access)):
    saved = {row["instance_key"]: row for row in repo.list_arr_services()}
    instances = []
    for key in ARR_INSTANCES:
        row = saved.get(key, {})
        instances.append({"key": key, "base_url": row.get("base_url", ""), "has_key": bool(row.get("api_key_ciphertext"))})
    return templates.TemplateResponse(request, "settings.html", {
        "instances": instances,
        "sync_status": repo.get_catalog()[1],
        "minimum_upgrade_height": repo.get_app_setting("minimum_upgrade_height", "1080"),
        "replace_enabled": os.getenv("MEDIASYNC_REPLACE_ENABLED", "false").lower() == "true",
        "notice": request.query_params.get("notice", ""),
    })


@app.post("/settings/connections")
def save_arr_connection(
    instance_key: str = Form(...), base_url: str = Form(""), api_key: str = Form(""),
    clear_key: str = Form(""), _authorized=Depends(require_settings_access),
):
    if instance_key not in ARR_INSTANCES:
        raise HTTPException(422, "Unknown Arr instance")
    base_url = base_url.strip().rstrip("/")
    if base_url:
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise HTTPException(422, "Enter a valid HTTP(S) service URL without embedded credentials")
    encrypted = encrypt_secret(api_key.strip()) if api_key.strip() else ("" if clear_key else None)
    repo.save_arr_service(instance_key, base_url, encrypted)
    return RedirectResponse("/settings?notice=connection_saved", status_code=303)


@app.post("/settings/general")
def save_general_settings(minimum_upgrade_height: int = Form(...), _authorized=Depends(require_settings_access)):
    if minimum_upgrade_height < 480 or minimum_upgrade_height > 2160:
        raise HTTPException(422, "Minimum image height must be between 480 and 2160")
    repo.set_app_settings({"minimum_upgrade_height": str(minimum_upgrade_height)})
    return RedirectResponse("/settings?notice=options_saved", status_code=303)


@app.post("/settings/catalog-sync")
def sync_arr_catalog(_authorized=Depends(require_settings_access)):
    configured = {row["instance_key"]: row for row in repo.list_arr_services()}
    for instance_key in ARR_INSTANCES:
        row = configured.get(instance_key)
        if not row or not row.get("base_url") or not row.get("api_key_ciphertext"):
            continue
        try:
            api_key = decrypt_secret(row["api_key_ciphertext"])
            sync_instance(instance_key, row["base_url"], api_key, repo)
        except Exception as exc:
            logger.exception("[ERROR] Catalog sync failed for instance=%s.", instance_key)
            repo.record_catalog_sync_error(instance_key, str(exc))
    return RedirectResponse("/?notice=catalog_sync_finished", status_code=303)


@app.post("/pairs/{media_key}/validate")
def validate_pair_from_web(media_key: str):
    try:
        result = repo.create_pair_validation(media_key)
        logger.info("[INFO] Web prevalidation request: id=%s state=%s duplicate=%s.", result.get("id"), result.get("state"), result.get("duplicate", False))
    except ValueError as exc:
        logger.error("[ERROR] Web prevalidation request failed for media_key=%s: %s", media_key, exc)
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/?notice=validation_queued", status_code=303)


@app.post("/validations/{validation_id}/reinspect")
def reinspect_pair_validation_from_web(validation_id: int):
    try:
        repo.requeue_pair_validation_inspection(validation_id)
        logger.info("[INFO] Web queued fresh track inspection: validation_id=%s.", validation_id)
    except ValueError as exc:
        logger.error("[ERROR] Web could not queue fresh inspection: validation_id=%s reason=%s.", validation_id, exc)
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/?notice=validation_queued", status_code=303)


@app.post("/validations/{validation_id}/audio-track")
def select_pair_audio_track_from_web(validation_id: int, stream_index: int = Form(...)):
    if not repo.get_pair_validation(validation_id):
        raise HTTPException(404, "validation not found")
    try:
        repo.select_pair_validation_audio_track(validation_id, stream_index)
        logger.info("[INFO] Web selected library audio track: validation_id=%s stream_index=%s.", validation_id, stream_index)
    except ValueError as exc:
        logger.error("[ERROR] Web audio track selection rejected: validation_id=%s stream_index=%s reason=%s.", validation_id, stream_index, exc)
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/?notice=audio_track_selected", status_code=303)


@app.post("/validations/{validation_id}/decision")
def decide_pair_validation_from_web(
    validation_id: int, decision: str = Form(...), note: str = Form(""),
):
    if decision not in {"approve_sync", "approve_replace", "reject"}:
        raise HTTPException(422, "unsupported validation decision")
    if decision == "approve_replace" and os.getenv("MEDIASYNC_REPLACE_ENABLED", "false").lower() != "true":
        raise HTTPException(409, "library replacement is disabled")
    if not repo.get_pair_validation(validation_id):
        raise HTTPException(404, "validation not found")
    try:
        result = repo.decide_pair_validation(validation_id, decision, note)
        logger.info("[INFO] Web decision recorded: id=%s decision=%s state=%s.", validation_id, decision, result.get("state"))
    except ValueError as exc:
        logger.error("[ERROR] Web decision rejected: id=%s decision=%s: %s", validation_id, decision, exc)
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/?notice=decision_saved", status_code=303)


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
