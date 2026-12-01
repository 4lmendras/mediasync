"""Approved, staged muxing and gated library replacement operations."""
import hashlib
import json
import logging
import os
import shutil
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from mediasync.engines.redsync_engine import OUTPUT_ROOT, RedSyncEngine
from mediasync.services.media_preflight import MEDIA_ROOTS

logger = logging.getLogger(__name__)


def _probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-show_format", "-of", "json", str(path)],
        check=False, capture_output=True, text=True, timeout=180, shell=False,
    )
    if result.returncode:
        logger.error("[ERROR] FFprobe rejected staged candidate path=%s exit_code=%s.", path, result.returncode)
        raise RuntimeError(f"ffprobe rejected staged output: {(result.stderr or result.stdout)[-2000:]}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("ffprobe returned invalid JSON for staged output") from exc


def _stream_counts(streams):
    return Counter((stream.get("codec_type"), stream.get("codec_name")) for stream in streams)


def verify_staged_sync(validation_id, snapshot, preflight, mux_info):
    output = Path(mux_info["output_path"]).resolve(strict=True)
    expected_dir = (OUTPUT_ROOT / f"pair-validation-{int(validation_id)}" / "output").resolve(strict=True)
    if os.path.commonpath((str(expected_dir), str(output))) != str(expected_dir):
        raise RuntimeError("staged output escaped its validation directory")
    probe = _probe(output)
    streams = probe.get("streams") or []
    library_streams = preflight["sources"]["library"].get("streams") or []
    upgrade_streams = preflight["sources"]["upgrade"].get("streams") or []
    expected = _stream_counts(upgrade_streams)
    selected_library = [s for s in library_streams if s.get("type") in {"audio", "subtitle"}]
    expected.update(_stream_counts(selected_library))
    actual = _stream_counts(streams)
    missing = []
    for key, count in expected.items():
        if actual[key] < count:
            missing.append({"type": key[0], "codec": key[1], "expected_at_least": count, "found": actual[key]})

    source_video = preflight["sources"]["upgrade"].get("video_dimensions") or {}
    target_video = next((s for s in streams if s.get("codec_type") == "video"), {})
    target_dimensions_match = bool(
        source_video.get("width") and source_video.get("height")
        and target_video.get("width") == source_video["width"]
        and target_video.get("height") == source_video["height"]
    )
    chapter_count = len(probe.get("chapters") or [])
    expected_chapters = int(preflight["sources"]["upgrade"].get("chapter_count") or 0)
    format_name = (probe.get("format") or {}).get("format_name", "")
    is_matroska = "matroska" in format_name.lower()
    size_bytes = output.stat().st_size
    passed = bool(size_bytes > 0 and is_matroska and target_dimensions_match and not missing and chapter_count >= expected_chapters)
    summary = {
        "passed": passed,
        "output_size_bytes": size_bytes,
        "output_format": format_name,
        "stream_counts": {f"{kind}:{codec}": count for (kind, codec), count in actual.items()},
        "missing_source_tracks": missing,
        "video_dimensions_match_upgrade": target_dimensions_match,
        "upgrade_chapters_expected": expected_chapters,
        "output_chapters": chapter_count,
        "all_upgrade_tracks_and_selected_library_audio_subtitles_present": not missing,
    }
    if not passed:
        logger.error("[ERROR] Staged candidate failed preservation checks: validation_id=%s details=%s.", validation_id, json.dumps(summary, ensure_ascii=False))
        raise RuntimeError(f"staged output failed preservation checks: {json.dumps(summary, ensure_ascii=False)}")
    logger.info("[INFO] Staged candidate passed preservation checks: validation_id=%s size_bytes=%s stream_count=%s chapters=%s.", validation_id, size_bytes, len(streams), chapter_count)
    logger.debug("[DEBUG] Staged candidate track summary: validation_id=%s tracks=%s.", validation_id, [(stream.get("codec_type"), stream.get("codec_name"), (stream.get("tags") or {}).get("language")) for stream in streams])
    digest = _sha256(output)
    return {
        **mux_info,
        "output_path": str(output),
        "output_size_bytes": size_bytes,
        "output_sha256": digest,
        "format": probe.get("format") or {},
        "streams": [
            {"index": s.get("index"), "type": s.get("codec_type"), "codec": s.get("codec_name"),
             "language": (s.get("tags") or {}).get("language"), "title": (s.get("tags") or {}).get("title"),
             "width": s.get("width"), "height": s.get("height"), "channels": s.get("channels")}
            for s in streams
        ],
        "preservation_check": summary,
    }


def run_approved_mux(validation_id, snapshot, preflight, engine: RedSyncEngine | None = None):
    engine = engine or RedSyncEngine()
    if (preflight.get("redsync_analysis") or {}).get("status") != "ok":
        logger.error("[ERROR] Refusing synchronization without a successful RedSync dry-run: validation_id=%s.", validation_id)
        raise ValueError("a successful RedSync dry-run is required before muxing")
    logger.info("[INFO] Starting approved synchronization: validation_id=%s.", validation_id)
    mux_info = engine.create_staged_output(validation_id, snapshot)
    return verify_staged_sync(validation_id, snapshot, preflight, mux_info)


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_signature(path):
    info = path.stat()
    return {"device": info.st_dev, "inode": info.st_ino, "size": info.st_size, "modified_ns": info.st_mtime_ns}


def replace_library_after_approval(validation_id, snapshot, result):
    logger.info("[INFO] Starting approved library replacement: validation_id=%s.", validation_id)
    if os.getenv("MEDIASYNC_REPLACE_ENABLED", "false").lower() != "true":
        logger.error("[ERROR] Replacement is disabled by MEDIASYNC_REPLACE_ENABLED: validation_id=%s.", validation_id)
        raise PermissionError("library replacement is disabled; set MEDIASYNC_REPLACE_ENABLED=true after configuring a writable worker mount")
    staged = result.get("staged_sync") or {}
    check = staged.get("preservation_check") or {}
    if not check.get("passed"):
        raise PermissionError("replacement requires a staged output that passed all preservation checks")
    if result.get("upgrade_quality_assessment") != "meets_minimum_height":
        raise PermissionError("replacement requires the upgrade to meet the configured minimum image height")
    output = Path(staged.get("output_path", "")).resolve(strict=True)
    stage_root = (OUTPUT_ROOT / f"pair-validation-{int(validation_id)}" / "output").resolve(strict=True)
    if os.path.commonpath((str(stage_root), str(output))) != str(stage_root) or output.suffix.lower() != ".mkv":
        raise ValueError("approved output is outside its staging directory or is not an MKV")
    if _sha256(output) != staged.get("output_sha256"):
        raise RuntimeError("staged output changed after approval")

    source = snapshot.get("library") or {}
    root = MEDIA_ROOTS.get("library")
    source_path = Path(source.get("media_path") or "")
    real_root = root.resolve(strict=True)
    target = source_path.resolve(strict=False)
    if os.path.commonpath((str(real_root), str(target))) != str(real_root):
        raise PermissionError("library target is outside the mounted library root")
    parent = target.parent.resolve(strict=True)
    if os.path.commonpath((str(real_root), str(parent))) != str(real_root):
        raise PermissionError("library target parent resolves outside the mounted library root")

    original_report = result.get("sources", {}).get("library", {})
    expected = {
        "device": original_report.get("stat_device"),
        "inode": original_report.get("stat_inode"),
        "size": original_report.get("size_bytes"),
        "modified_ns": original_report.get("modified_ns"),
    }
    backup = target.with_name(f".{target.name}.mediasync-backup-{int(validation_id)}")
    temporary = target.with_name(f".{target.name}.mediasync-tmp-{int(validation_id)}")
    # Recover the crash window after moving the original to backup but before installing staged output.
    if not target.exists() and backup.is_file():
        if temporary.is_file() and _sha256(temporary) == staged["output_sha256"]:
            os.replace(temporary, target)
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            return {"target_path": str(target), "backup_path": str(backup), "output_sha256": staged["output_sha256"], "recovered_after_restart": True}
        os.replace(backup, target)
        raise RuntimeError("incomplete replacement was rolled back from its backup; approve replacement again")
    if not target.is_file():
        raise PermissionError("library target is not a regular file under the mounted library root")
    if _sha256(target) == staged["output_sha256"] and backup.is_file():
        return {"target_path": str(target), "backup_path": str(backup), "output_sha256": staged["output_sha256"], "recovered_after_restart": True}
    if backup.exists():
        raise FileExistsError(f"backup already exists and target is not the approved output: {backup}")
    current = _source_signature(target)
    if current != expected:
        logger.error("[ERROR] Library source changed after prevalidation: validation_id=%s target=%s.", validation_id, target)
        raise RuntimeError("library source changed after prevalidation; refusing to replace it")
    original_stat = target.stat()
    if original_stat.st_uid != os.geteuid() or original_stat.st_gid != os.getegid():
        raise PermissionError("worker UID/GID must match the library file owner/group to preserve ownership during replacement")
    if temporary.exists():
        temporary.unlink()
    original_mode = target.stat().st_mode & 0o777
    try:
        shutil.copyfile(output, temporary)
        os.chmod(temporary, original_mode)
        with temporary.open("rb+") as staged_file:
            os.fsync(staged_file.fileno())
        if temporary.stat().st_size != output.stat().st_size or _sha256(temporary) != staged["output_sha256"]:
            raise RuntimeError("same-filesystem replacement copy failed verification")
        if _source_signature(target) != expected:
            raise RuntimeError("library source changed while preparing the replacement")
        logger.debug("[DEBUG] Verified replacement copy is ready: validation_id=%s temporary=%s.", validation_id, temporary)
        os.replace(target, backup)
        try:
            os.replace(temporary, target)
        except Exception:
            os.replace(backup, target)
            raise
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary.exists():
            temporary.unlink()

    logger.info("[INFO] Library file replaced and original backed up: validation_id=%s target=%s backup=%s.", validation_id, target, backup)
    return {
        "target_path": str(target), "backup_path": str(backup),
        "output_sha256": staged["output_sha256"], "recovered_after_restart": False,
        "replaced_at": datetime.now(timezone.utc).isoformat(),
    }
