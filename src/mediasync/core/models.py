from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4


class JobState(str, Enum):
    QUEUED = "queued"
    INSPECTING = "inspecting"
    SYNCING = "syncing"
    AWAITING_REVIEW = "awaiting_review"
    READY_FOR_APPROVAL = "ready_for_approval"
    MUXING = "muxing"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DecisionKind(str, Enum):
    APPROVE_SYNC = "approve_sync"
    RETRY_SYNC = "retry_sync"
    REJECT = "reject"
    APPROVE_MUX = "approve_mux"


@dataclass
class Job:
    id: str = field(default_factory=lambda: str(uuid4()))
    batch_id: str | None = None
    state: JobState = JobState.QUEUED
    reference_path: str = ""
    secondary_path: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    progress: int = 0
    stage: str = "queued"
    result_json: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass
class ReviewDecision:
    id: str = field(default_factory=lambda: str(uuid4()))
    job_id: str = ""
    kind: DecisionKind = DecisionKind.REJECT
    actor: str = "web"
    note: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
