"""Multiplexing contract only; no media command is executed by this scaffold."""
from mediasync.core.models import Job


class MkvToolNixMuxer:
    def build_plan(self, job: Job, approved_tracks: dict) -> dict:
        raise NotImplementedError("Track inspection and an explicit approval flow are required first.")

    def execute_approved_plan(self, job: Job, plan: dict) -> str:
        if not plan.get("approval_id"):
            raise PermissionError("Muxing requires a recorded approval.")
        if plan.get("preserve_all_source_tracks") is not True:
            raise ValueError("The plan must preserve every original source track.")
        raise NotImplementedError("Mux execution is not implemented in the initial scaffold.")
