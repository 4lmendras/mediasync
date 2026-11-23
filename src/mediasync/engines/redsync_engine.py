"""RedSync adapter boundary. Intentionally has no CLI arguments or invocation."""
from mediasync.core.contracts import SyncAssessment
from mediasync.core.models import Job


class RedSyncEngine:
    def __init__(self, binary: str | None = None):
        self.binary = binary

    def inspect_and_sync(self, job: Job) -> SyncAssessment:
        raise NotImplementedError(
            "RedSync CLI adapter is not configured. Inspect the installed binary and "
            "its matching upstream documentation before implementing invocation/parsing."
        )
