"""SQLite repository; transaction-safe job claim and state transitions."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from mediasync.core.contracts import CreateJob, ProgressEvent
from mediasync.core.models import Job, JobState, ReviewDecision


class SQLiteJobRepository:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            schema = Path(__file__).with_name("schema.sql").read_text()
            conn.executescript(schema)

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

    def record_arr_webhook(self, source_app: str, source_role: str, payload: dict):
        """Persist a webhook once; identical retries from Arr are idempotent."""
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        event_type = str(payload.get("eventType") or payload.get("event_type") or "unknown")
        received_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO arr_webhook_events"
                "(source_app,source_role,payload_hash,event_type,received_at,payload_json) "
                "VALUES(?,?,?,?,?,?)",
                (source_app, source_role, payload_hash, event_type, received_at, payload_json),
            )
            row = c.execute(
                "SELECT id FROM arr_webhook_events WHERE source_app=? AND source_role=? AND payload_hash=?",
                (source_app, source_role, payload_hash),
            ).fetchone()
        return {"id": row["id"], "duplicate": cur.rowcount == 0, "event_type": event_type}
