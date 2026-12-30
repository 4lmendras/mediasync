"""SQLite repository; transaction-safe job claim and state transitions."""
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from mediasync.core.contracts import CreateJob, ProgressEvent
from mediasync.core.models import Job, JobState, ReviewDecision
from mediasync.integrations.arr import normalize_arr_payload


class SQLiteJobRepository:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            schema = Path(__file__).with_name("schema.sql").read_text()
            conn.executescript(schema)
        self._backfill_arr_media_sources()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @staticmethod
    def _job(row):
        return Job(**{**dict(row), "state": JobState(row["state"]), "result_json": json.loads(row["result_json"])})

    def create(self, request: CreateJob, batch_id=None):
        job = Job(batch_id=batch_id, reference_path=request.reference_path, secondary_path=request.secondary_path)
        with self._connect() as c:
            c.execute("INSERT INTO jobs(id,batch_id,state,reference_path,secondary_path,created_at,updated_at,progress,stage,result_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (job.id, job.batch_id, job.state.value, job.reference_path, job.secondary_path, job.created_at, job.updated_at, 0, job.stage, "{}"))
        return job

    def create_batch(self, requests: list[CreateJob], label: str = ""):
        from uuid import uuid4
        batch_id = str(uuid4())
        created = [Job(batch_id=batch_id, reference_path=r.reference_path, secondary_path=r.secondary_path) for r in requests]
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT INTO batches(id,created_at,label) VALUES(?,?,?)", (batch_id, now, label))
            c.executemany("INSERT INTO jobs(id,batch_id,state,reference_path,secondary_path,created_at,updated_at,progress,stage,result_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          [(j.id, batch_id, j.state.value, j.reference_path, j.secondary_path, now, now, 0, j.stage, "{}") for j in created])
            c.commit()
        return batch_id, created

    def get(self, job_id):
        with self._connect() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def list(self, limit=100):
        with self._connect() as c:
            rows = c.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (min(max(limit, 1), 500),)).fetchall()
        return [self._job(row) for row in rows]

    def claim_next(self):
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT id FROM jobs WHERE state=? ORDER BY created_at LIMIT 1", (JobState.QUEUED.value,)).fetchone()
            if not row:
                c.commit(); return None
            now = datetime.now(timezone.utc).isoformat()
            c.execute("UPDATE jobs SET state=?,stage=?,updated_at=? WHERE id=? AND state=?", (JobState.INSPECTING.value, "claimed", now, row["id"], JobState.QUEUED.value))
            result = c.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()
            c.commit()
        return self._job(result)

    def transition(self, job_id, expected, target, stage):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            cur = c.execute("UPDATE jobs SET state=?,stage=?,updated_at=? WHERE id=? AND state=?", (target, stage, now, job_id, expected))
            if cur.rowcount != 1:
                raise ValueError("state transition conflict")
        return self.get(job_id)

    def decide(self, job_id, decision: ReviewDecision):
        next_state = {"approve_sync": JobState.QUEUED, "retry_sync": JobState.QUEUED,
                      "reject": JobState.REJECTED, "approve_mux": JobState.QUEUED}.get(decision.kind.value)
        if not next_state:
            raise ValueError("unsupported decision")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row or row["state"] not in (JobState.AWAITING_REVIEW.value, JobState.READY_FOR_APPROVAL.value):
                c.rollback(); raise ValueError("job is not awaiting a decision")
            c.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)", (decision.id, job_id, decision.kind.value, decision.actor, decision.note, decision.created_at))
            c.execute("UPDATE jobs SET state=?,stage=?,updated_at=? WHERE id=?", (next_state.value, "decision_recorded", now, job_id))
            c.commit()
        return self.get(job_id)

    def record_event(self, job_id, event: ProgressEvent):
        with self._connect() as c:
            c.execute("INSERT INTO events(job_id,created_at,stage,message,progress,details_json) VALUES(?,?,?,?,?,?)",
                      (job_id, datetime.now(timezone.utc).isoformat(), event.stage, event.message, event.progress, json.dumps(event.details or {})))

    def _store_arr_media_sources(self, conn, event_id, source_app, source_role, payload, received_at):
        for item in normalize_arr_payload(source_app, source_role, payload):
            conn.execute(
                "INSERT OR IGNORE INTO arr_media_sources("
                "webhook_event_id,source_app,source_role,event_type,is_upgrade,media_key,media_type,"
                "title,year,season_number,episode_number,episode_tvdb_id,arr_path,media_path,"
                "path_mapping_status,quality,width,height,audio_languages_json,"
                "subtitle_languages_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id, item["source_app"], item["source_role"], item["event_type"],
                    int(item["is_upgrade"]), item["media_key"], item["media_type"], item["title"],
                    item["year"], item["season_number"], item["episode_number"],
                    item["episode_tvdb_id"], item["arr_path"], item["media_path"],
                    item["path_mapping_status"], item["quality"], item["width"], item["height"],
                    json.dumps(item["audio_languages"], ensure_ascii=False),
                    json.dumps(item["subtitle_languages"], ensure_ascii=False), received_at,
                ),
            )

    def _backfill_arr_media_sources(self):
        """Normalize events captured before this table was introduced."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT e.id,e.source_app,e.source_role,e.payload_json,e.received_at "
                "FROM arr_webhook_events e WHERE NOT EXISTS "
                "(SELECT 1 FROM arr_media_sources s WHERE s.webhook_event_id=e.id)"
            ).fetchall()
            for row in rows:
                self._store_arr_media_sources(
                    conn, row["id"], row["source_app"], row["source_role"],
                    json.loads(row["payload_json"]), row["received_at"],
                )

    def record_arr_webhook(self, source_app: str, source_role: str, payload: dict):
        """Persist an Arr webhook and its normalized media entries idempotently."""
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        event_type = str(payload.get("eventType") or payload.get("event_type") or "unknown")
        received_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            c.execute("BEGIN IMMEDIATE")
            cur = c.execute(
                "INSERT OR IGNORE INTO arr_webhook_events"
                "(source_app,source_role,payload_hash,event_type,received_at,payload_json) "
                "VALUES(?,?,?,?,?,?)",
                (source_app, source_role, payload_hash, event_type, received_at, payload_json),
            )
            row = c.execute(
                "SELECT id,received_at FROM arr_webhook_events WHERE source_app=? AND source_role=? AND payload_hash=?",
                (source_app, source_role, payload_hash),
            ).fetchone()
            self._store_arr_media_sources(
                c, row["id"], source_app, source_role, payload, row["received_at"],
            )
            c.commit()
        return {
            "id": row["id"], "duplicate": cur.rowcount == 0, "event_type": event_type,
            "normalized_count": len(normalize_arr_payload(source_app, source_role, payload)),
        }

    def list_arr_media_sources(self, limit=100):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM arr_media_sources ORDER BY created_at DESC,id DESC LIMIT ?",
                (min(max(int(limit), 1), 500),),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["is_upgrade"] = bool(item["is_upgrade"])
            item["audio_languages"] = json.loads(item.pop("audio_languages_json"))
            item["subtitle_languages"] = json.loads(item.pop("subtitle_languages_json"))
            results.append(item)
        return results


    @staticmethod
    def _spanish_audio_status(source):
        if not source:
            return "unknown"
        # The library-role Arr instance is configured to contain Spanish audio.
        # Its media tags are informational and can be wrong or unset.
        if source.get("source_role") == "library":
            return "assumed_by_library_role"
        languages = [str(value).strip().lower() for value in source.get("audio_languages", [])]
        if any(value in {"spa", "es", "spanish", "español", "castellano"} for value in languages):
            return "detected"
        if not languages or all(value in {"und", "unknown", "unk"} for value in languages):
            return "unknown"
        return "not_detected"

    def list_arr_media_pairs(self):
        """Return the latest library/upgrade source per stable media identity."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT s.* FROM arr_media_sources s WHERE s.id=("
                "SELECT latest.id FROM arr_media_sources latest "
                "WHERE latest.media_key=s.media_key AND latest.source_role=s.source_role "
                "ORDER BY latest.created_at DESC,latest.id DESC LIMIT 1"
                ") ORDER BY s.created_at DESC,s.id DESC"
            ).fetchall()

        grouped = {}
        for row in rows:
            source = dict(row)
            source["is_upgrade"] = bool(source["is_upgrade"])
            source["audio_languages"] = json.loads(source.pop("audio_languages_json"))
            source["subtitle_languages"] = json.loads(source.pop("subtitle_languages_json"))
            media_key = source["media_key"]
            item = grouped.setdefault(media_key, {
                "media_key": media_key, "media_type": source["media_type"],
                "title": source["title"], "year": source["year"],
                "library": None, "upgrade": None,
            })
            role = source["source_role"]
            item[role] = source
            if source.get("title"):
                item["title"] = source["title"]
            if source.get("year"):
                item["year"] = source["year"]

        pairs = []
        for item in grouped.values():
            library = item["library"]
            upgrade = item["upgrade"]
            if library and upgrade:
                item["pair_state"] = "awaiting_validation"
            elif library:
                item["pair_state"] = "awaiting_upgrade"
            else:
                item["pair_state"] = "awaiting_library"
            item["library_spanish_audio"] = self._spanish_audio_status(library)
            pairs.append(item)
        return pairs

    def save_arr_service(self, instance_key, base_url, api_key_ciphertext):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            old = conn.execute("SELECT api_key_ciphertext FROM arr_service_settings WHERE instance_key=?", (instance_key,)).fetchone()
            ciphertext = api_key_ciphertext if api_key_ciphertext is not None else (old[0] if old else "")
            conn.execute(
                "INSERT INTO arr_service_settings(instance_key,base_url,api_key_ciphertext,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(instance_key) DO UPDATE SET base_url=excluded.base_url,api_key_ciphertext=excluded.api_key_ciphertext,updated_at=excluded.updated_at",
                (instance_key, base_url.rstrip("/"), ciphertext, now),
            )

    def get_arr_service(self, instance_key):
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM arr_service_settings WHERE instance_key=?", (instance_key,)).fetchone()
        return dict(row) if row else None

    def list_arr_services(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM arr_service_settings ORDER BY instance_key").fetchall()
        return [dict(row) for row in rows]

    def save_catalog_items(self, instance_key, items):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM arr_catalog_items WHERE instance_key=?", (instance_key,))
            conn.executemany(
                "INSERT INTO arr_catalog_items(instance_key,media_key,media_type,parent_key,season_number,episode_number,payload_json,synced_at) VALUES(?,?,?,?,?,?,?,?)",
                [(instance_key, item["media_key"], item["media_type"], item.get("parent_key"), item.get("season_number"), item.get("episode_number"), json.dumps(item, ensure_ascii=False), now) for item in items],
            )
            conn.execute(
                "INSERT INTO arr_instance_sync(instance_key,state,message,item_count,synced_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(instance_key) DO UPDATE SET state=excluded.state,message=excluded.message,synced_at=excluded.synced_at",
                (instance_key, "ok", "", len(items), now),
            )
            conn.commit()

    def record_catalog_sync_error(self, instance_key, message):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO arr_instance_sync(instance_key,state,message,item_count,synced_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(instance_key) DO UPDATE SET state=excluded.state,message=excluded.message,synced_at=excluded.synced_at",
                (instance_key, "error", message[:500], 0, datetime.now(timezone.utc).isoformat()),
            )

    def get_catalog(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT payload_json,instance_key,synced_at FROM arr_catalog_items ORDER BY media_type,payload_json").fetchall()
            sync = conn.execute("SELECT * FROM arr_instance_sync ORDER BY instance_key").fetchall()
        result = {}
        for row in rows:
            item = json.loads(row["payload_json"])
            item["instance_key"] = row["instance_key"]
            item["synced_at"] = row["synced_at"]
            result.setdefault(item["media_type"], []).append(item)
        return result, [dict(row) for row in sync]

    def get_app_setting(self, key, default=""):
        with self._connect() as conn:
            row = conn.execute("SELECT setting_value FROM app_settings WHERE setting_key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_app_settings(self, values):
        with self._connect() as conn:
            conn.executemany("INSERT INTO app_settings(setting_key,setting_value) VALUES(?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value", values.items())


    def create_pair_validation(self, media_key):
        pair = next((item for item in self.list_arr_media_pairs()
                     if item["media_key"] == media_key), None)
        if not pair or not pair.get("library") or not pair.get("upgrade"):
            raise ValueError("pair requires both library and upgrade sources")
        snapshot = {"media_key": media_key, "library": pair["library"], "upgrade": pair["upgrade"]}
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = conn.execute(
                "SELECT id,state FROM pair_validations WHERE media_key=? "
                "AND state IN ('queued','inspecting','awaiting_review','plan_queued','planning','sync_approved','muxing','ready_for_approval','replace_approved','replacing') ORDER BY id DESC LIMIT 1",
                (media_key,),
            ).fetchone()
            if active:
                conn.commit()
                return {"id": active["id"], "state": active["state"], "duplicate": True}
            cur = conn.execute(
                "INSERT INTO pair_validations(media_key,state,source_snapshot_json,result_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (media_key, "queued", json.dumps(snapshot, ensure_ascii=False), "{}", now, now),
            )
            validation_id = cur.lastrowid
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "queued", "Manual prevalidation requested.", "{}"),
            )
            conn.commit()
        return {"id": validation_id, "state": "queued", "duplicate": False}

    def requeue_stale_pair_validations(self, stale_seconds=900):
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(seconds=stale_seconds)).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            inspect_cur = conn.execute(
                "UPDATE pair_validations SET state='queued',updated_at=? "
                "WHERE state='inspecting' AND updated_at<?",
                (now.isoformat(), cutoff),
            )
            mux_cur = conn.execute(
                "UPDATE pair_validations SET state='sync_approved',updated_at=? "
                "WHERE state='muxing' AND updated_at<?",
                (now.isoformat(), cutoff),
            )
            plan_cur = conn.execute(
                "UPDATE pair_validations SET state='plan_queued',updated_at=? "
                "WHERE state='planning' AND updated_at<?",
                (now.isoformat(), cutoff),
            )
            replace_cur = conn.execute(
                "UPDATE pair_validations SET state='replace_approved',updated_at=? "
                "WHERE state='replacing' AND updated_at<?",
                (now.isoformat(), cutoff),
            )
            conn.commit()
        return inspect_cur.rowcount + mux_cur.rowcount + plan_cur.rowcount + replace_cur.rowcount

    def record_pair_validation_event(self, validation_id, stage, message, details=None):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, datetime.now(timezone.utc).isoformat(), stage, message, json.dumps(details or {}, ensure_ascii=False)),
            )

    def list_pair_validation_events(self, validation_id):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pair_validation_events WHERE validation_id=? ORDER BY id",
                (validation_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json"))
            result.append(item)
        return result

    def decide_pair_validation(self, validation_id, decision, note="", actor="web"):
        transitions = {
            ("awaiting_review", "approve_sync"): "sync_approved",
            ("ready_for_approval", "approve_replace"): "replace_approved",
            ("awaiting_review", "reject"): "rejected",
            ("ready_for_approval", "reject"): "rejected",
        }
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT state,result_json FROM pair_validations WHERE id=?", (validation_id,)).fetchone()
            target = transitions.get((row["state"], decision)) if row else None
            if not target:
                conn.rollback()
                raise ValueError("decision is not valid for this validation state")
            report = json.loads(row["result_json"])
            if decision == "approve_sync" and (report.get("redsync_analysis") or {}).get("status") != "ok":
                conn.rollback()
                raise ValueError("cannot approve muxing without a successful RedSync dry-run")
            if decision == "approve_sync" and (report.get("audio_track_selection") or {}).get("status") != "selected":
                conn.rollback()
                raise ValueError("cannot approve muxing until a library audio track has been selected")
            timing = (report.get("redsync_analysis") or {}).get("timing_assessment")
            audio_map = (report.get("redsync_analysis") or {}).get("audio_alignment") or {}
            if decision == "approve_sync" and int(audio_map.get("samples") or 0) < 4:
                conn.rollback()
                raise ValueError("cannot approve muxing without at least four reliable audio anchors")
            if decision == "approve_sync" and not timing:
                conn.rollback()
                raise ValueError("cannot approve muxing until a fresh audio timing assessment is available")
            if decision == "approve_sync" and timing.get("requires_manual_review"):
                conn.rollback()
                raise ValueError("cannot approve muxing while an audio timing mismatch is unresolved")
            if decision == "approve_replace" and not (report.get("staged_sync") or {}).get("preservation_check", {}).get("passed"):
                conn.rollback()
                raise ValueError("cannot approve replacement without passing staged-output preservation checks")
            if decision == "approve_replace" and not (report.get("redsync_analysis") or {}).get("timing_assessment"):
                conn.rollback()
                raise ValueError("cannot approve replacement without a recorded audio timing assessment")
            if decision == "approve_replace" and (report.get("redsync_analysis") or {}).get("timing_assessment", {}).get("requires_manual_review"):
                conn.rollback()
                raise ValueError("cannot approve replacement while an audio timing mismatch remains unresolved")
            if decision == "approve_replace" and report.get("upgrade_quality_assessment") != "meets_minimum_height":
                conn.rollback()
                raise ValueError("cannot approve replacement when the upgrade does not meet the configured quality threshold")
            conn.execute(
                "INSERT INTO pair_validation_decisions(id,validation_id,decision,actor,note,created_at) VALUES(?,?,?,?,?,?)",
                (str(uuid4()), validation_id, decision, actor, note.strip()[:1000], now),
            )
            conn.execute("UPDATE pair_validations SET state=?,updated_at=? WHERE id=?", (target, now, validation_id))
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "decision", decision, json.dumps({"note": note.strip()[:1000], "actor": actor}, ensure_ascii=False)),
            )
            conn.commit()
        return self.get_pair_validation(validation_id)

    def requeue_pair_validation_inspection(self, validation_id):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT state,result_json FROM pair_validations WHERE id=?", (validation_id,)).fetchone()
            if not row or row["state"] != "awaiting_review":
                conn.rollback()
                raise ValueError("only a validation awaiting review can be reinspected")
            conn.execute(
                "UPDATE pair_validations SET state='queued',result_json='{}',error=NULL,updated_at=? WHERE id=? AND state='awaiting_review'",
                (now, validation_id),
            )
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "reinspection_queued", "Queued a fresh inspection to identify library audio tracks.", "{}"),
            )
            conn.commit()
        return self.get_pair_validation(validation_id)

    def select_pair_validation_audio_track(self, validation_id, stream_index, actor="web"):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT state,result_json FROM pair_validations WHERE id=?", (validation_id,)).fetchone()
            if not row or row["state"] != "awaiting_review":
                conn.rollback()
                raise ValueError("audio track can only be selected while awaiting review")
            result = json.loads(row["result_json"])
            selection = result.get("audio_track_selection") or {}
            candidate = next((item for item in selection.get("candidates", []) if item.get("stream_index") == int(stream_index)), None)
            if not candidate:
                conn.rollback()
                raise ValueError("selected stream is not an available library audio candidate")
            eligible = selection.get("eligible_stream_indices") or []
            if int(stream_index) not in eligible:
                conn.rollback()
                raise ValueError("selected stream is not an eligible Spanish track candidate")
            selection["selected_stream_index"] = int(stream_index)
            selection["selection_method"] = "manual"
            selection["status"] = "selected"
            selection["selected_track"] = candidate
            result["audio_track_selection"] = selection
            result["redsync_analysis"] = {"status": "queued", "dry_run": True}
            conn.execute(
                "UPDATE pair_validations SET state='plan_queued',result_json=?,updated_at=? WHERE id=? AND state='awaiting_review'",
                (json.dumps(result, ensure_ascii=False), now, validation_id),
            )
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "audio_track_selected", "Selected the library audio track; RedSync dry-run queued.", json.dumps({"stream_index": int(stream_index), "codec": candidate.get("codec"), "language_tag": candidate.get("language_tag"), "actor": actor}, ensure_ascii=False)),
            )
            conn.commit()
        return self.get_pair_validation(validation_id)

    def complete_pair_plan(self, validation_id, analysis):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT result_json FROM pair_validations WHERE id=? AND state='planning'", (validation_id,)).fetchone()
            if not row:
                conn.rollback()
                raise ValueError("validation state transition conflict")
            result = json.loads(row["result_json"])
            result["redsync_analysis"] = analysis
            reasons = result.setdefault("review_reasons", [])
            timing_reason = "audio_alignment_unresolved"
            reasons[:] = [reason for reason in reasons if reason != "audio_timing_mismatch_unresolved"]
            if (analysis.get("timing_assessment") or {}).get("requires_manual_review"):
                if timing_reason not in reasons:
                    reasons.append(timing_reason)
            else:
                reasons[:] = [reason for reason in reasons if reason != timing_reason]
            if analysis.get("status") != "ok":
                if "redsync_dry_run_failed" not in reasons:
                    reasons.append("redsync_dry_run_failed")
            else:
                reasons[:] = [reason for reason in reasons if reason != "redsync_dry_run_failed"]
            conn.execute(
                "UPDATE pair_validations SET state='awaiting_review',result_json=?,updated_at=? WHERE id=? AND state='planning'",
                (json.dumps(result, ensure_ascii=False), now, validation_id),
            )
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "redsync_analysis", "RedSync dry-run completed for the selected Spanish audio track.", json.dumps({"status": analysis.get("status"), "selected_stream_index": analysis.get("selected_audio_stream_index")}, ensure_ascii=False)),
            )
            conn.commit()
        return self.get_pair_validation(validation_id)

    def claim_next_pair_validation(self):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id,state FROM pair_validations WHERE state IN ('queued','plan_queued','sync_approved','replace_approved') "
                "ORDER BY CASE state WHEN 'replace_approved' THEN 0 WHEN 'sync_approved' THEN 1 WHEN 'plan_queued' THEN 2 ELSE 3 END,created_at,id LIMIT 1"
            ).fetchone()
            if not row:
                conn.commit()
                return None
            action, claimed_state = {
                "queued": ("inspect", "inspecting"),
                "plan_queued": ("plan", "planning"),
                "sync_approved": ("mux", "muxing"),
                "replace_approved": ("replace", "replacing"),
            }[row["state"]]
            conn.execute(
                "UPDATE pair_validations SET state=?,updated_at=? WHERE id=? AND state=?",
                (claimed_state, now, row["id"], row["state"]),
            )
            claimed = conn.execute(
                "SELECT * FROM pair_validations WHERE id=?", (row["id"],)
            ).fetchone()
            conn.commit()
        result = dict(claimed)
        result["source_snapshot"] = json.loads(result.pop("source_snapshot_json"))
        result["result"] = json.loads(result.pop("result_json"))
        result["claimed_action"] = action
        return result

    def complete_pair_validation(self, validation_id, result):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE pair_validations SET state='awaiting_review',result_json=?,updated_at=? "
                "WHERE id=? AND state='inspecting'",
                (json.dumps(result, ensure_ascii=False), now, validation_id),
            )
            if cur.rowcount != 1:
                raise ValueError("validation state transition conflict")
            analysis_status = (result.get("redsync_analysis") or {}).get("status", "not_started")
            if analysis_status == "needs_audio_track_selection":
                event_message = "Source inspection completed; awaiting audio selection."
            elif analysis_status == "skipped":
                event_message = "Source inspection completed; RedSync analysis skipped because a source or required stream is unavailable."
            else:
                event_message = "Source inspection and RedSync dry-run completed; awaiting review."
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "sync_analysis", event_message, json.dumps({"outcome": result.get("outcome"), "redsync_status": analysis_status}, ensure_ascii=False)),
            )

    def complete_staged_pair_sync(self, validation_id, result):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT result_json FROM pair_validations WHERE id=? AND state='muxing'", (validation_id,)).fetchone()
            if not row:
                conn.rollback()
                raise ValueError("validation state transition conflict")
            previous = json.loads(row["result_json"])
            previous["staged_sync"] = result
            conn.execute(
                "UPDATE pair_validations SET state='ready_for_approval',result_json=?,updated_at=? WHERE id=? AND state='muxing'",
                (json.dumps(previous, ensure_ascii=False), now, validation_id),
            )
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "staged_sync", "Output created in staging and verified; awaiting replacement approval.", json.dumps({"output_path": result.get("output_path"), "preservation_passed": result.get("preservation_check", {}).get("passed")}, ensure_ascii=False)),
            )
            conn.commit()

    def complete_pair_replacement(self, validation_id, replacement):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT result_json FROM pair_validations WHERE id=? AND state='replacing'", (validation_id,)).fetchone()
            if not row:
                conn.rollback()
                raise ValueError("validation state transition conflict")
            result = json.loads(row["result_json"])
            result["replacement"] = replacement
            conn.execute(
                "UPDATE pair_validations SET state='completed',result_json=?,updated_at=? WHERE id=? AND state='replacing'",
                (json.dumps(result, ensure_ascii=False), now, validation_id),
            )
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "replacement", "Library entry atomically replaced; original retained as backup.", json.dumps(replacement, ensure_ascii=False)),
            )
            conn.commit()

    def fail_pair_validation(self, validation_id, error):
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE pair_validations SET state='failed',error=?,updated_at=? "
                "WHERE id=? AND state IN ('inspecting','planning','muxing','replacing')",
                (str(error)[:2000], now, validation_id),
            )
            if cur.rowcount != 1:
                raise ValueError("validation state transition conflict")
            conn.execute(
                "INSERT INTO pair_validation_events(validation_id,created_at,stage,message,details_json) VALUES(?,?,?,?,?)",
                (validation_id, now, "failed", str(error)[:500], "{}"),
            )

    def count_active_pair_validations(self):
        with self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM pair_validations WHERE state IN "
                "('queued','inspecting','awaiting_review','plan_queued','planning','sync_approved',"
                "'muxing','ready_for_approval','replace_approved','replacing')"
            ).fetchone()[0]

    def list_pair_validations(self, limit=100):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pair_validations ORDER BY created_at DESC,id DESC LIMIT ?",
                (min(max(int(limit), 1), 500),),
            ).fetchall()
        return [self._validation(row) for row in rows]

    def get_pair_validation(self, validation_id):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM pair_validations WHERE id=?", (validation_id,)
            ).fetchone()
        return self._validation(row) if row else None

    @staticmethod
    def _validation(row):
        if not row:
            return None
        item = dict(row)
        item["source_snapshot"] = json.loads(item.pop("source_snapshot_json"))
        item["result"] = json.loads(item.pop("result_json"))
        return item
