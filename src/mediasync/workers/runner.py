"""Worker for manually requested, read-only pair preflight validations."""
import logging
import os
import time

from mediasync.database.repository import SQLiteJobRepository
from mediasync.engines.redsync_engine import RedSyncEngine
from mediasync.services.media_preflight import inspect_pair
from mediasync.services.media_processing import replace_library_after_approval, run_approved_mux

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main():
    enabled = os.getenv("MEDIASYNC_WORKER_ENABLED", "false").lower() == "true"
    poll_seconds = max(int(os.getenv("MEDIASYNC_WORKER_POLL_SECONDS", "3")), 1)
    db_path = os.getenv("MEDIASYNC_DB", "/data/mediasync.sqlite3")
    repo = SQLiteJobRepository(db_path)
    redsync = RedSyncEngine()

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
            action = validation["claimed_action"]
            if action == "inspect":
                minimum_height = int(repo.get_app_setting("minimum_upgrade_height", "1080"))
                result = inspect_pair(validation["source_snapshot"], minimum_height)
                library = result["sources"].get("library", {})
                upgrade = result["sources"].get("upgrade", {})
                library_has_audio = any(stream.get("type") == "audio" for stream in library.get("streams", []))
                upgrade_has_video = any(stream.get("type") == "video" for stream in upgrade.get("streams", []))
                if library.get("available") and upgrade.get("available") and library_has_audio and upgrade_has_video:
                    result["redsync_analysis"] = redsync.analyze(validation_id, validation["source_snapshot"])
                    if result["redsync_analysis"]["status"] != "ok":
                        result["review_reasons"].append("redsync_dry_run_failed")
                else:
                    result["redsync_analysis"] = {"status": "skipped", "reason": "sources or required streams are unavailable"}
                    result["review_reasons"].append("redsync_analysis_skipped")
                repo.complete_pair_validation(validation_id, result)
                logging.info("Preflight %s finished; awaiting manual review.", validation_id)
            elif action == "mux":
                staged = run_approved_mux(validation_id, validation["source_snapshot"], validation["result"], redsync)
                repo.complete_staged_pair_sync(validation_id, staged)
                logging.info("Validation %s staged and verified; awaiting replacement approval.", validation_id)
            elif action == "replace":
                replacement = replace_library_after_approval(validation_id, validation["source_snapshot"], validation["result"])
                repo.complete_pair_replacement(validation_id, replacement)
                logging.info("Validation %s replaced its library entry and retained the backup.", validation_id)
            else:
                raise ValueError(f"unknown validation action: {action}")
        except Exception:
            logging.exception("Validation %s action %s failed.", validation_id, validation.get("claimed_action"))
            try:
                repo.fail_pair_validation(validation_id, "validation_operation_failed; inspect worker logs")
            except Exception:
                logging.exception("Could not persist failure for preflight %s.", validation_id)


if __name__ == "__main__":
    main()
