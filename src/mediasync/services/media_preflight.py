"""Read-only inspection of a matched library/upgrade source pair."""
import json
import logging
import os
import re
import subprocess
from pathlib import Path


logger = logging.getLogger(__name__)

MEDIA_ROOTS = {"library": Path("/media/library"), "upgrade": Path("/media/upgrade")}
QUALITY_PATTERN = re.compile(r"(?<!\d)(2160|1440|1080|720|576|480|360)p", re.IGNORECASE)


def _arr_quality_height(quality):
    value = str(quality or "")
    match = QUALITY_PATTERN.search(value)
    if match:
        return int(match.group(1))
    upper = value.upper()
    if "SDTV" in upper or "DVD" in upper:
        return 576
    return None


def _dimension_height_hint(width, height):
    if not width or not height:
        return None
    if width >= 3840 and height >= 1600:
        return 2160
    # Cropped widescreen encodes commonly have about 800 active lines at 1920px.
    if width >= 1920 and height >= 800:
        return 1080
    if width >= 1280 and height >= 530:
        return 720
    if width >= 720 and height >= 560:
        return 576
    if width >= 640 and height >= 400:
        return 480
    if width >= 540 and height >= 300:
        return 480
    return None


def _run_json(command, timeout):
    result = subprocess.run(
        command, check=False, capture_output=True, text=True, timeout=timeout,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "command failed").strip()
        raise RuntimeError(message[-2000:])
    return json.loads(result.stdout)


def _allowed_path(source):
    role = source.get("source_role")
    root = MEDIA_ROOTS.get(role)
    path_text = source.get("media_path")
    if source.get("path_mapping_status") != "mapped" or not path_text:
        return None, "path_not_mapped"
    if root is None:
        return None, "invalid_source_role"
    path = Path(path_text)
    try:
        real_root = root.resolve(strict=True)
        real_path = path.resolve(strict=True)
        if os.path.commonpath((str(real_root), str(real_path))) != str(real_root):
            return None, "path_outside_read_only_source"
    except FileNotFoundError:
        return None, "media_root_or_file_missing"
    except (OSError, ValueError):
        return None, "file_missing_or_unresolvable"
    if not real_path.is_file():
        return None, "not_a_regular_file"
    if not os.access(real_path, os.R_OK):
        return None, "file_not_readable"
    return real_path, None


def _stream_summary(stream):
    tags = stream.get("tags") or {}
    summary = {
        "index": stream.get("index"),
        "type": stream.get("codec_type"),
        "codec": stream.get("codec_name"),
        "language_tag": tags.get("language"),
        "title": tags.get("title"),
        "default": bool((stream.get("disposition") or {}).get("default", 0)),
        "forced": bool((stream.get("disposition") or {}).get("forced", 0)),
        "attached_pic": bool((stream.get("disposition") or {}).get("attached_pic", 0)),
    }
    for key in (
        "width", "height", "display_aspect_ratio", "sample_aspect_ratio",
        "channels", "channel_layout", "sample_rate", "pix_fmt",
        "r_frame_rate", "avg_frame_rate", "start_time", "duration",
    ):
        if stream.get(key) is not None:
            summary[key] = stream[key]
    return summary


def _mediainfo_summary(path):
    try:
        data = _run_json(["mediainfo", "--Output=JSON", str(path)], timeout=90)
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return {"available": False, "error": str(exc)[:500]}
    tracks = ((data.get("media") or {}).get("track") or [])
    selected = []
    for track in tracks:
        kind = track.get("@type")
        if kind not in {"Video", "Audio", "Text"}:
            continue
        item = {"type": kind}
        for key in (
            "Format", "CodecID", "Width", "Height", "DisplayAspectRatio",
            "Language", "Language_String3", "Channel(s)", "ChannelLayout",
            "SamplingRate",
        ):
            if track.get(key) is not None:
                item[key] = track[key]
        selected.append(item)
    return {"available": True, "tracks": selected}


def inspect_source(source):
    role = source.get("source_role")
    report = {
        "source_role": role,
        "source_app": source.get("source_app"),
        "arr_path": source.get("arr_path"),
        "media_path": source.get("media_path"),
        "path_mapping_status": source.get("path_mapping_status"),
        "arr_quality": source.get("quality"),
        "arr_quality_height_hint": _arr_quality_height(source.get("quality")),
        "arr_name": Path(source.get("arr_path") or "").name,
        "arr_name_quality_height_hint": _arr_quality_height(Path(source.get("arr_path") or "").name),
        "available": False,
    }
    path, path_error = _allowed_path(source)
    if path_error:
        logger.error("[ERROR] Preflight source is unavailable: role=%s reason=%s.", role, path_error)
        report["error"] = path_error
        return report

    try:
        initial_stat = path.stat()
    except OSError:
        logger.error("[ERROR] Source disappeared before inspection: role=%s.", role)
        report["error"] = "file_disappeared_before_inspection"
        return report
    initial_signature = (initial_stat.st_dev, initial_stat.st_ino, initial_stat.st_size, initial_stat.st_mtime_ns)
    report.update({
        "available": True,
        "size_bytes": initial_stat.st_size,
        "modified_ns": initial_stat.st_mtime_ns,
        "stat_device": initial_stat.st_dev,
        "stat_inode": initial_stat.st_ino,
    })
    try:
        probe = _run_json(
            ["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-show_format", "-of", "json", str(path)],
            timeout=120,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        logger.error("[ERROR] FFprobe inspection failed: role=%s error=%s.", role, exc)
        report["error"] = f"ffprobe_failed: {str(exc)[:1000]}"
        return report

    streams = probe.get("streams") or []
    report["streams"] = [_stream_summary(stream) for stream in streams]
    report["chapter_count"] = len(probe.get("chapters") or [])
    report["format"] = {
        key: (probe.get("format") or {}).get(key)
        for key in ("format_name", "duration", "size", "bit_rate")
        if (probe.get("format") or {}).get(key) is not None
    }
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if video:
        width, height = video.get("width"), video.get("height")
        report["video_dimensions"] = {"width": width, "height": height}
        report["dimension_height_hint"] = _dimension_height_hint(width, height)
        report["display_aspect_ratio"] = video.get("display_aspect_ratio")
    else:
        report["video_dimensions"] = None
        report["dimension_height_hint"] = None
        report["error"] = "no_video_stream"

    report["audio_stream_count"] = sum(1 for stream in streams if stream.get("codec_type") == "audio")
    report["subtitle_stream_count"] = sum(1 for stream in streams if stream.get("codec_type") == "subtitle")
    report["mediainfo"] = _mediainfo_summary(path)
    logger.debug("[DEBUG] Source inspected: role=%s size_bytes=%s audio_tracks=%s subtitle_tracks=%s chapters=%s.", role, report.get("size_bytes"), report.get("audio_stream_count"), report.get("subtitle_stream_count"), report.get("chapter_count"))
    try:
        final_stat = path.stat()
        final_signature = (final_stat.st_dev, final_stat.st_ino, final_stat.st_size, final_stat.st_mtime_ns)
        report["stable_during_inspection"] = final_signature == initial_signature
        if not report["stable_during_inspection"]:
            logger.error("[ERROR] Source changed while being inspected: role=%s.", role)
            report["error"] = "file_changed_during_inspection"
    except OSError:
        report["stable_during_inspection"] = False
        report["error"] = "file_disappeared_during_inspection"
    return report


def assess_upgrade_quality(upgrade_report, minimum_height=1080):
    if upgrade_report.get("error") or not upgrade_report.get("available"):
        return "unverifiable"
    hints = [
        upgrade_report.get("arr_quality_height_hint"),
        upgrade_report.get("arr_name_quality_height_hint"),
        upgrade_report.get("dimension_height_hint"),
    ]
    evidence = [hint >= minimum_height for hint in hints if hint is not None]
    if not evidence:
        return "unverifiable"
    if all(evidence) and len(evidence) >= 2:
        return "meets_minimum_height"
    if not any(evidence) and len(evidence) >= 2:
        return "below_minimum_height"
    if len(evidence) >= 2:
        return "metadata_conflict"
    return "insufficient_evidence"



def _spanish_audio_track_selection(library_report):
    tracks = [stream for stream in library_report.get("streams", []) if stream.get("type") == "audio"]
    candidates = []
    for stream in tracks:
        language = str(stream.get("language_tag") or "").strip().lower().replace("_", "-")
        title = str(stream.get("title") or "").strip().lower()
        tokens = {part for part in re.split(r"[^a-záéíóúñ]+", title) if part}
        spanish = language in {"spa", "es", "spanish", "castellano", "español", "espanol"} or language.startswith("es-") or bool(tokens & {"spanish", "castellano", "español", "espanol"})
        candidates.append({
            "stream_index": stream.get("index"),
            "codec": stream.get("codec"),
            "language_tag": stream.get("language_tag"),
            "title": stream.get("title"),
            "channels": stream.get("channels"),
            "channel_layout": stream.get("channel_layout"),
            "default": stream.get("default", False),
            "spanish_detected": spanish,
        })

    matched = [track for track in candidates if track["spanish_detected"]]
    selected = None
    method = None
    eligible = matched or candidates
    if len(matched) == 1:
        selected, method = matched[0], "language_tag_or_title"
    elif len(matched) > 1:
        ac3 = [track for track in matched if str(track.get("codec") or "").lower() == "ac3"]
        defaults = [track for track in matched if track.get("default")]
        if len(ac3) == 1:
            selected, method = ac3[0], "spanish_ac3_priority"
        elif len(defaults) == 1:
            selected, method = defaults[0], "single_default_spanish_track"
    elif len(candidates) == 1:
        selected, method = candidates[0], "single_track_assumed_by_library_role"

    return {
        "status": "selected" if selected else ("requires_selection" if candidates else "unavailable"),
        "selected_stream_index": selected.get("stream_index") if selected else None,
        "selection_method": method,
        "library_role_guarantees_spanish": True,
        "selection_note": "Audio tags are evidence only; the library instance is configured to contain Spanish audio.",
        "candidates": candidates,
        "eligible_stream_indices": [track.get("stream_index") for track in eligible],
    }


def _rate(value):
    """Parse an FFprobe frame-rate fraction, returning None when unavailable."""
    try:
        numerator, denominator = str(value).split("/", 1)
        denominator = float(denominator)
        return float(numerator) / denominator if denominator else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def assess_audio_timing(preflight, analysis):
    """Flag frame-rate conversions RedSync's proposed audio timeline did not apply."""
    sources = preflight.get("sources") or {}
    library = sources.get("library") or {}
    upgrade = sources.get("upgrade") or {}
    library_video = next((s for s in library.get("streams", []) if s.get("type") == "video" and not s.get("attached_pic")), {})
    upgrade_video = next((s for s in upgrade.get("streams", []) if s.get("type") == "video" and not s.get("attached_pic")), {})
    library_fps = _rate(library_video.get("avg_frame_rate") or library_video.get("r_frame_rate"))
    upgrade_fps = _rate(upgrade_video.get("avg_frame_rate") or upgrade_video.get("r_frame_rate"))

    def duration(report):
        try:
            value = float((report.get("format") or {}).get("duration"))
            return value if value > 0 else None
        except (TypeError, ValueError):
            return None

    upgrade_duration = duration(upgrade)
    extraction = analysis.get("audio_extraction") or {}
    audio_duration = extraction.get("duration_seconds")
    try:
        audio_duration = float(audio_duration) if audio_duration is not None else None
    except (TypeError, ValueError):
        audio_duration = None
    plan = (analysis.get("json_result") or {}).get("sources") or []
    audio_plan = next((s for s in plan if "audio" in (s.get("roles") or [])), {})
    scale = audio_plan.get("scale")
    fps_stretch = bool(audio_plan.get("fps_stretch"))

    nominal_factor = library_fps / upgrade_fps if library_fps and upgrade_fps else None
    duration_factor = upgrade_duration / audio_duration if audio_duration and upgrade_duration else None
    fps_mismatch = nominal_factor is not None and abs(nominal_factor - 1.0) > 0.002
    # RedSync may report the applied stretch either as a scale or as its explicit
    # fps_stretch marker. A successful process exit alone is not evidence of it.
    expected_scale = duration_factor if duration_factor is not None else nominal_factor
    try:
        scale_applied = abs(float(scale) - expected_scale) <= 0.002 if scale is not None and expected_scale is not None else False
    except (TypeError, ValueError):
        scale_applied = False
    duration_mismatch = duration_factor is not None and abs(duration_factor - 1.0) > 0.002
    compensated = fps_stretch or scale_applied
    # Video FPS differences are contextual evidence. The extracted audio's
    # duration is the stronger signal when available; flag FPS alone only when
    # that track duration could not be measured.
    unresolved_timing_mismatch = duration_mismatch or (fps_mismatch and audio_duration is None)
    requires_review = bool(unresolved_timing_mismatch and not compensated)

    if requires_review and fps_mismatch:
        classification = "frame_rate_conversion_unresolved"
    elif requires_review:
        classification = "audio_duration_mismatch_unresolved"
    elif fps_mismatch and compensated:
        classification = "frame_rate_conversion_compensated"
    elif fps_mismatch:
        classification = "fps_diff_audio_duration_matches"
    elif duration_mismatch and compensated:
        classification = "audio_duration_adjustment_compensated"
    elif duration_mismatch:
        classification = "audio_duration_mismatch"
    elif library_fps and upgrade_fps:
        classification = "same_frame_rate"
    else:
        classification = "insufficient_frame_rate_data"

    return {
        "classification": classification,
        "library_video_fps": library_fps,
        "upgrade_video_fps": upgrade_fps,
        "nominal_target_timestamp_factor": nominal_factor,
        "audio_duration_seconds": audio_duration,
        "upgrade_duration_seconds": upgrade_duration,
        "duration_ratio_upgrade_to_audio": duration_factor,
        "redsync_audio_scale": scale,
        "redsync_audio_delay_ms": audio_plan.get("delay_ms"),
        "redsync_audio_score": audio_plan.get("score"),
        "redsync_audio_drift_ppm": audio_plan.get("drift_ppm"),
        "redsync_fps_conversion": audio_plan.get("fps_conversion"),
        "redsync_fps_stretch": fps_stretch,
        "requires_manual_review": requires_review,
        "review_reason": "RedSync did not apply the required audio timeline conversion" if requires_review else None,
    }


def inspect_pair(source_snapshot, minimum_upgrade_height=1080):
    logger.info("[INFO] Starting pair preflight: media_key=%s minimum_upgrade_height=%s.", source_snapshot.get("media_key"), minimum_upgrade_height)
    sources = {}
    for role in ("library", "upgrade"):
        source = source_snapshot.get(role)
        sources[role] = inspect_source(source) if source else {
            "source_role": role, "available": False, "error": "source_missing",
        }

    upgrade_quality = assess_upgrade_quality(sources["upgrade"], minimum_upgrade_height)
    audio_track_selection = _spanish_audio_track_selection(sources["library"])
    issues = []
    for role, report in sources.items():
        if not report.get("available"):
            issues.append(f"{role}_source_unavailable")
        if report.get("error"):
            issues.append(f"{role}_{report['error']}")
        if report.get("available") and report.get("audio_stream_count", 0) == 0:
            issues.append(f"{role}_has_no_audio_stream")
    if upgrade_quality != "meets_minimum_height":
        issues.append(f"upgrade_quality_{upgrade_quality}")
    if audio_track_selection["status"] == "requires_selection":
        issues.append("library_spanish_audio_track_requires_manual_selection")
    elif audio_track_selection["status"] == "unavailable":
        issues.append("library_audio_track_unavailable")

    logger.info("[INFO] Pair preflight completed: media_key=%s quality=%s review_reasons=%s.", source_snapshot.get("media_key"), upgrade_quality, len(issues))
    logger.debug("[DEBUG] Pair preflight review reasons: media_key=%s reasons=%s.", source_snapshot.get("media_key"), issues)
    return {
        "outcome": "awaiting_review",
        "read_only": True,
        "review_required": True,
        "upgrade_quality_assessment": upgrade_quality,
        "minimum_upgrade_height": minimum_upgrade_height,
        "library_audio_policy": "castellano_guaranteed_by_library_role",
        "audio_track_selection": audio_track_selection,
        "subtitle_source_role": "library",
        "subtitle_streams_expected_from_library": sources["library"].get("subtitle_stream_count", 0),
        "recode_policy": "stream_copy_only; preserve the selected source codec, including AC3",
        "sources": sources,
        "review_reasons": issues,
    }
