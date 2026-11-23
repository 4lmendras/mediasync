"""Stable boundaries between API, worker and external-tool adapters."""
from dataclasses import dataclass
from typing import Any, Protocol

from .models import DecisionKind, Job, ReviewDecision


@dataclass
class CreateJob:
    reference_path: str
    secondary_path: str


@dataclass
class ProgressEvent:
    stage: str
    message: str
    progress: int | None = None
    details: dict[str, Any] | None = None


@dataclass
class SyncAssessment:
    outcome: str  # accepted | review | failed
    summary: dict[str, Any]
    review_reasons: list[str]


class JobRepository(Protocol):
    def create(self, request: CreateJob, batch_id: str | None = None) -> Job: ...
    def get(self, job_id: str) -> Job | None: ...
    def list(self, limit: int = 100) -> list[Job]: ...
    def claim_next(self) -> Job | None: ...
    def transition(self, job_id: str, expected: str, target: str, stage: str) -> Job: ...
    def decide(self, job_id: str, decision: ReviewDecision) -> Job: ...
    def record_event(self, job_id: str, event: ProgressEvent) -> None: ...


class SyncEngine(Protocol):
    def inspect_and_sync(self, job: Job) -> SyncAssessment: ...


class Muxer(Protocol):
    def build_plan(self, job: Job, approved_tracks: dict[str, Any]) -> dict[str, Any]: ...
    def execute_approved_plan(self, job: Job, plan: dict[str, Any]) -> str: ...


class DecisionService(Protocol):
    def submit(self, job_id: str, kind: DecisionKind, note: str = "") -> Job: ...
