"""Worker for manually requested, read-only pair preflight validations."""
import logging
import os
import time

from mediasync.database.repository import SQLiteJobRepository
from mediasync.engines.redsync_engine import RedSyncEngine
from mediasync.services.media_preflight import inspect_pair
from mediasync.services.media_processing import replace_library_after_approval, run_approved_mux

logging.basicConfig(level=os.getenv("MEDIASYNC_LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger().setLevel(os.getenv("MEDIASYNC_LOG_LEVEL", "INFO").upper())


def main():
    enabled = os.getenv("MEDIASYNC_WORKER_ENABLED", "false").lower() == "true"
    poll_seconds = max(int(os.getenv("MEDIASYNC_WORKER_POLL_SECONDS", "3")), 1)
    db_path = os.getenv("MEDIASYNC_DB", "/data/mediasync.sqlite3")
    repo = SQLiteJobRepository(db_path)
    redsync = RedSyncEngine()

    if not enabled:
        logging.info("[INFO] MediaSync worker is disabled; waiting without processing validation jobs.")
        while True:
            time.sleep(3600)

    recovered = repo.requeue_stale_pair_validations()
    if recovered:
        logging.info("[INFO] Recovered %s stale validation job(s) after worker startup.", recovered)
    logging.info("[INFO] MediaSync worker enabled; polling validation queue every %s seconds.", poll_seconds)
    while True:
        validation = repo.claim_next_pair_validation()
        if not validation:
            time.sleep(poll_seconds)
            continue
        validation_id = validation["id"]
        try:
            action = validation["claimed_action"]
            logging.info("[INFO] Claimed validation id=%s action=%s.", validation_id, action)
            if action == "inspect":
                logging.debug("[DEBUG] Starting source inspection for validation id=%s.", validation_id)
                minimum_height = int(repo.get_app_setting("minimum_upgrade_height", "1080"))
                result = inspect_pair(validation["source_snapshot"], minimum_height)
                library = result["sources"].get("library", {})
                upgrade = result["sources"].get("upgrade", {})
                library_has_audio = any(stream.get("type") == "audio" for stream in library.get("streams", []))
                upgrade_has_video = any(stream.get("type") == "video" for stream in upgrade.get("streams", []))
                logging.debug("[DEBUG] Validation id=%s source availability: library=%s upgrade=%s library_audio=%s upgrade_video=%s.", validation_id, library.get("available"), upgrade.get("available"), library_has_audio, upgrade_has_video)
                if library.get("available") and upgrade.get("available") and library_has_audio and upgrade_has_video:
                    selection = result.get("audio_track_selection") or {}
                    if selection.get("status") == "selected":
                        result["redsync_analysis"] = redsync.analyze(validation_id, validation["source_snapshot"], result)
                        if result["redsync_analysis"]["status"] != "ok":
                            logging.error("[ERROR] RedSync dry-run failed for validation id=%s exit_code=%s.", validation_id, result["redsync_analysis"].get("exit_code"))
                            result["review_reasons"].append("redsync_dry_run_failed")
                    else:
                        result["redsync_analysis"] = {"status": "needs_audio_track_selection", "dry_run": True}
                        logging.info("[INFO] Validation id=%s waits for manual Spanish audio selection; candidates=%s.", validation_id, len(selection.get("eligible_stream_indices", [])))
                else:
                    result["redsync_analysis"] = {"status": "skipped", "reason": "sources or required streams are unavailable"}
                    result["review_reasons"].append("redsync_analysis_skipped")
                repo.complete_pair_validation(validation_id, result)
                logging.info("[INFO] Prevalidation id=%s finished; awaiting manual review. quality=%s redsync=%s.", validation_id, result.get("upgrade_quality_assessment"), (result.get("redsync_analysis") or {}).get("status"))
            elif action == "plan":
                result = validation["result"]
                analysis = redsync.analyze(validation_id, validation["source_snapshot"], result)
                repo.complete_pair_plan(validation_id, analysis)
                logging.info("[INFO] RedSync dry-run completed after audio selection: validation id=%s status=%s.", validation_id, analysis.get("status"))
            elif action == "mux":
                staged = run_approved_mux(validation_id, validation["source_snapshot"], validation["result"], redsync)
                repo.complete_staged_pair_sync(validation_id, staged)
                logging.info("[INFO] Synchronization complete for validation id=%s; candidate=%s bytes=%s. Awaiting review.", validation_id, staged.get("output_path"), staged.get("output_size_bytes"))
            elif action == "replace":
                replacement = replace_library_after_approval(validation_id, validation["source_snapshot"], validation["result"])
                repo.complete_pair_replacement(validation_id, replacement)
                logging.info("[INFO] Library replacement complete for validation id=%s; target=%s backup=%s.", validation_id, replacement.get("target_path"), replacement.get("backup_path"))
            else:
                raise ValueError(f"unknown validation action: {action}")
        except Exception:
            logging.exception("[ERROR] Validation id=%s action=%s failed.", validation_id, validation.get("claimed_action"))
            try:
                repo.fail_pair_validation(validation_id, "validation_operation_failed; inspect worker logs")
            except Exception:
                logging.exception("[ERROR] Could not persist failed state for validation id=%s.", validation_id)


if __name__ == "__main__":
    main()
