"""Worker for manually requested, read-only pair preflight validations."""
import logging
import os
import time

from mediasync.database.repository import SQLiteJobRepository
from mediasync.services.media_preflight import inspect_pair

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main():
    enabled = os.getenv("MEDIASYNC_WORKER_ENABLED", "false").lower() == "true"
    poll_seconds = max(int(os.getenv("MEDIASYNC_WORKER_POLL_SECONDS", "3")), 1)
    db_path = os.getenv("MEDIASYNC_DB", "/data/mediasync.sqlite3")
    repo = SQLiteJobRepository(db_path)

    if not enabled:
        logging.info("Read-only preflight worker is disabled.")
        while True:
            time.sleep(3600)

    recovered = repo.requeue_stale_pair_validations()
    if recovered:
        logging.warning("Requeued %s stale preflight request(s).", recovered)
    logging.info("Read-only preflight worker enabled; it will not claim sync jobs.")
    while True:
        validation = repo.claim_next_pair_validation()
        if not validation:
            time.sleep(poll_seconds)
            continue
        validation_id = validation["id"]
        try:
            minimum_height = int(repo.get_app_setting("minimum_upgrade_height", "1080"))
            result = inspect_pair(validation["source_snapshot"], minimum_height)
            repo.complete_pair_validation(validation_id, result)
            logging.info("Preflight %s finished; awaiting manual review.", validation_id)
        except Exception:
            logging.exception("Preflight %s failed.", validation_id)
            try:
                repo.fail_pair_validation(validation_id, "preflight_failed; inspect worker logs")
            except Exception:
                logging.exception("Could not persist failure for preflight %s.", validation_id)


if __name__ == "__main__":
    main()
