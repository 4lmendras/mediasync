"""Pinned RedSync v0.2.2 command adapter.

The first invocation is always a dry-run. A real remux requires the separately
recorded approve_sync decision and writes only to an isolated staging folder.
"""
import json
import logging
import os
import time
import shutil
import subprocess
from pathlib import Path

from mediasync.services.media_preflight import MEDIA_ROOTS
from mediasync.services.file_identity import matches_report


logger = logging.getLogger(__name__)
OUTPUT_ROOT = Path(os.getenv("MEDIASYNC_OUTPUT_ROOT", "/output/mediasync"))


class RedSyncEngine:
    def __init__(self, binary: str | None = None, timeout: int | None = None):
        self.binary = binary or os.getenv("MEDIASYNC_REDSYNC_BINARY", "/usr/local/bin/RedSync")
        self.timeout = timeout or int(os.getenv("MEDIASYNC_REDSYNC_TIMEOUT_SECONDS", "7200"))

    @staticmethod
    def _sources(snapshot):
        library = snapshot.get("library") or {}
        upgrade = snapshot.get("upgrade") or {}
        if not library.get("media_path") or not upgrade.get("media_path"):
            raise ValueError("both mapped source paths are required")
        return library, upgrade

    def _checked_source_path(self, validation_id, role, snapshot, preflight):
        source = snapshot.get(role) or {}
        report = (preflight.get("sources") or {}).get(role) or {}
        path_text = source.get("media_path")
        if not path_text:
            raise ValueError(f"mapped {role} source path is required")
        root = MEDIA_ROOTS[role].resolve(strict=True)
        path = Path(path_text).resolve(strict=True)
        if os.path.commonpath((str(root), str(path))) != str(root) or not path.is_file():
            raise PermissionError(f"{role} source is outside its allowed media root")
        if not matches_report(path, report):
            logger.error("[ERROR] %s source changed since preflight: validation_id=%s.", role.capitalize(), validation_id)
            raise RuntimeError(f"{role} source changed since preflight")
        return str(path)

    def _command(self, validation_id, snapshot, dry_run, audio_path, subtitle_path, video_path):
        work_dir = OUTPUT_ROOT / f"pair-validation-{int(validation_id)}"
        plan_dir = work_dir / "plan"
        output_dir = work_dir / "output"
        destination = plan_dir if dry_run else output_dir
        destination.mkdir(parents=True, exist_ok=True)
        command = [
            self.binary,
            "--video", str(video_path),
            "--audio", str(audio_path),
            "--subs", str(subtitle_path),
            "--keep",
        ]
        if dry_run:
            command.append("--dry-run")
        else:
            # This folder belongs only to this validation; remove stale partial
            # output before retrying a crashed/failed worker operation.
            for child in destination.iterdir():
                if child.is_file() or child.is_symlink():
                    child.unlink()
                elif child.is_dir():
                    shutil.rmtree(child)
            command.extend(["--output", f"mediasync-validation-{int(validation_id)}.mkv"])
        command.extend(["--out-dir", str(destination), "--json"])
        return command, work_dir, destination

    def _run(self, command, work_dir):
        if not Path(self.binary).is_file() and shutil.which(self.binary) is None:
            logger.error("[ERROR] RedSync executable was not found: %s", self.binary)
            raise FileNotFoundError(f"RedSync binary not found: {self.binary}")
        logger.debug("[DEBUG] Running RedSync command: %r", command)
        started = time.monotonic()
        result = subprocess.run(
            command,
            cwd=work_dir,
            check=False,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            shell=False,
        )
        elapsed = time.monotonic() - started
        logger.info("[INFO] RedSync process finished: exit_code=%s elapsed_seconds=%.1f.", result.returncode, elapsed)
        if result.returncode:
            logger.error("[ERROR] RedSync returned exit_code=%s: %s", result.returncode, (result.stderr or result.stdout or "no output")[-2000:])
        parsed = None
        parse_error = None
        try:
            parsed = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            parse_error = str(exc)
        return {
            "exit_code": result.returncode,
            "stdout": result.stdout[-200_000:],
            "stderr": result.stderr[-50_000:],
            "json_result": parsed,
            "json_parse_error": parse_error,
        }

    def _extract_library_audio_track(self, validation_id, snapshot, preflight):
        selection = preflight.get("audio_track_selection") or {}
        stream_index = selection.get("selected_stream_index")
        if selection.get("status") != "selected" or stream_index is None:
            raise ValueError("a selected Spanish library audio track is required")
        source_report = (preflight.get("sources") or {}).get("library") or {}
        source_path_text = self._checked_source_path(validation_id, "library", snapshot, preflight)
        source_path = Path(source_path_text)
        stream = next((item for item in source_report.get("streams", []) if item.get("type") == "audio" and item.get("index") == int(stream_index)), None)
        if not stream:
            raise ValueError("selected stream index is not an audio stream in the preflight report")
        work_dir = OUTPUT_ROOT / f"pair-validation-{int(validation_id)}"
        input_dir = work_dir / "inputs"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_path = input_dir / f"library-audio-{int(stream_index)}.mka"
        command = [
            "ffmpeg", "-v", "error", "-i", str(source_path),
            "-map", f"0:{int(stream_index)}", "-c:a", "copy", "-vn", "-sn", "-dn",
            "-map_metadata", "0", "-metadata:s:a:0", "language=spa", "-f", "matroska", "-y", str(output_path),
        ]
        logger.info("[INFO] Extracting selected library audio by stream-copy: validation_id=%s stream_index=%s codec=%s.", validation_id, stream_index, stream.get("codec"))
        logger.debug("[DEBUG] Audio extraction command: %r", command)
        extracted = subprocess.run(command, check=False, capture_output=True, text=True, timeout=self.timeout, shell=False)
        if extracted.returncode != 0 or not output_path.is_file() or output_path.stat().st_size <= 0:
            logger.error("[ERROR] Selected audio extraction failed: validation_id=%s exit_code=%s stderr=%s.", validation_id, extracted.returncode, (extracted.stderr or "")[-2000:])
            raise RuntimeError("FFmpeg could not extract the selected library audio track")
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_streams", "-show_format", "-of", "json", str(output_path)],
            check=False, capture_output=True, text=True, timeout=120, shell=False,
        )
        try:
            probe_data = json.loads(probe.stdout) if probe.returncode == 0 else {}
            output_streams = probe_data.get("streams", [])
            audio_duration = float((probe_data.get("format") or {}).get("duration") or output_streams[0].get("duration"))
        except json.JSONDecodeError:
            output_streams = []
            audio_duration = None
        except (TypeError, ValueError, IndexError):
            audio_duration = None
        current_source = self._checked_source_path(validation_id, "library", snapshot, preflight)
        if current_source != source_path_text or len(output_streams) != 1 or output_streams[0].get("codec_name") != stream.get("codec"):
            logger.error("[ERROR] Extracted audio codec/source changed or did not match selected source track: validation_id=%s.", validation_id)
            raise RuntimeError("extracted audio did not preserve the selected source codec")
        logger.info("[INFO] Selected audio extracted without recoding: validation_id=%s path=%s codec=%s size_bytes=%s.", validation_id, output_path, stream.get("codec"), output_path.stat().st_size)
        return {
            "output_path": str(output_path.resolve()),
            "source_path": str(source_path),
            "source_stream_index": int(stream_index),
            "source_codec": stream.get("codec"),
            "output_codec": output_streams[0].get("codec_name"),
            "language_tag": "spa",
            "stream_copy": True,
            "reencoded": False,
            "duration_seconds": audio_duration,
        }

    @staticmethod
    def _select_reference_audio(preflight):
        streams = [
            stream for stream in ((preflight.get("sources") or {}).get("upgrade") or {}).get("streams", [])
            if stream.get("type") == "audio"
        ]
        if not streams:
            raise ValueError("the upgrade file has no reference audio track")
        english = [
            stream for stream in streams
            if str(stream.get("language_tag") or "").lower() in {"eng", "en", "english"}
            or str(stream.get("language_tag") or "").lower().startswith("en-")
        ]
        if len(english) == 1:
            return english[0], "unique_english_track"
        defaults = [stream for stream in streams if stream.get("default")]
        if len(defaults) == 1:
            return defaults[0], "unique_default_track"
        if len(streams) == 1:
            return streams[0], "only_upgrade_audio_track"
        return streams[0], "first_upgrade_audio_track_fallback"

    def _extract_reference_audio_track(self, validation_id, snapshot, preflight):
        source_report = (preflight.get("sources") or {}).get("upgrade") or {}
        source_path = Path(self._checked_source_path(validation_id, "upgrade", snapshot, preflight))
        stream, selection_method = self._select_reference_audio(preflight)
        stream_index = int(stream.get("index"))
        input_dir = OUTPUT_ROOT / f"pair-validation-{int(validation_id)}" / "inputs"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_path = input_dir / f"upgrade-reference-audio-{stream_index}.mka"
        language = str(stream.get("language_tag") or "und")
        command = [
            "ffmpeg", "-v", "error", "-i", str(source_path),
            "-map", f"0:{stream_index}", "-c:a", "copy", "-vn", "-sn", "-dn",
            "-map_metadata", "0", "-metadata:s:a:0", f"language={language}",
            "-f", "matroska", "-y", str(output_path),
        ]
        logger.info(
            "[INFO] Extracting RedSync reference audio by stream-copy: validation_id=%s stream_index=%s codec=%s language=%s selection=%s.",
            validation_id, stream_index, stream.get("codec"), language, selection_method,
        )
        logger.debug("[DEBUG] Reference audio extraction command: %r", command)
        extracted = subprocess.run(command, check=False, capture_output=True, text=True, timeout=self.timeout, shell=False)
        if extracted.returncode != 0 or not output_path.is_file() or output_path.stat().st_size <= 0:
            logger.error("[ERROR] Reference audio extraction failed: validation_id=%s exit_code=%s stderr=%s.", validation_id, extracted.returncode, (extracted.stderr or "")[-2000:])
            raise RuntimeError("FFmpeg could not extract the selected upgrade reference audio")
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_streams", "-show_format", "-of", "json", str(output_path)],
            check=False, capture_output=True, text=True, timeout=120, shell=False,
        )
        try:
            probe_data = json.loads(probe.stdout) if probe.returncode == 0 else {}
            output_streams = probe_data.get("streams", [])
            duration = float((probe_data.get("format") or {}).get("duration") or output_streams[0].get("duration"))
        except (json.JSONDecodeError, TypeError, ValueError, IndexError):
            output_streams = []
            duration = None
        self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        if len(output_streams) != 1 or output_streams[0].get("codec_name") != stream.get("codec"):
            logger.error("[ERROR] Extracted reference audio codec did not match selected upgrade stream: validation_id=%s.", validation_id)
            raise RuntimeError("extracted reference audio did not preserve the selected upgrade codec")
        return {
            "output_path": str(output_path.resolve()),
            "source_path": str(source_path),
            "source_stream_index": stream_index,
            "source_codec": stream.get("codec"),
            "output_codec": output_streams[0].get("codec_name"),
            "language_tag": language,
            "selection_method": selection_method,
            "stream_copy": True,
            "reencoded": False,
            "duration_seconds": duration,
        }

    def _audio_sync_command(self, reference_path, target_path, dry_run, output_path=None, alignment_plan_path=None):
        command = [
            self.binary, "sync", str(reference_path), str(target_path),
            "--format", "mka", "--language", "spa", "--json", "--events-json",
        ]
        if dry_run:
            command.append("--dry-run")
        else:
            command.extend(["--output", str(output_path)])
            if alignment_plan_path:
                command.extend(["--write-alignment-plan", str(alignment_plan_path)])
        return command

    @staticmethod
    def _single_sync_result(result):
        parsed = result.get("json_result")
        if isinstance(parsed, list):
            return parsed[0] if len(parsed) == 1 and isinstance(parsed[0], dict) else None
        return parsed if isinstance(parsed, dict) else None

    def analyze(self, validation_id, snapshot, preflight):
        logger.info("[INFO] Starting standalone audio-to-audio RedSync analysis for validation id=%s.", validation_id)
        extraction = self._extract_library_audio_track(validation_id, snapshot, preflight)
        reference = self._extract_reference_audio_track(validation_id, snapshot, preflight)
        work_dir = OUTPUT_ROOT / f"pair-validation-{int(validation_id)}"
        work_dir.mkdir(parents=True, exist_ok=True)
        command = self._audio_sync_command(reference["output_path"], extraction["output_path"], dry_run=True)
        result = self._run(command, work_dir)
        self._checked_source_path(validation_id, "library", snapshot, preflight)
        self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        alignment = self._single_sync_result(result)
        has_anchors = bool(
            alignment
            and int(alignment.get("samples") or 0) >= 4
            and isinstance(alignment.get("segments"), list)
            and len(alignment["segments"]) >= 1
            and isinstance(alignment.get("scale"), (int, float))
            and float(alignment.get("scale")) > 0
        )
        result.update({
            "status": "ok" if result["exit_code"] == 0 and has_anchors else "error",
            "command": command,
            "dry_run": True,
            "audio_alignment": alignment,
        })
        result["audio_extraction"] = extraction
        result["reference_audio_extraction"] = reference
        result["selected_audio_stream_index"] = extraction["source_stream_index"]
        if result["status"] == "error" and not result.get("stderr"):
            result["error"] = result.get("json_parse_error") or "RedSync did not produce at least four reliable audio anchors"
        logger.info(
            "[INFO] RedSync audio-to-audio dry-run result: validation_id=%s status=%s samples=%s scale=%s sync_ms=%s residual_ms=%s.",
            validation_id, result["status"], (alignment or {}).get("samples"), (alignment or {}).get("scale"),
            (alignment or {}).get("sync_ms"), (alignment or {}).get("residual_ms"),
        )
        if result.get("json_parse_error"):
            logger.error("[ERROR] RedSync JSON output could not be parsed for validation id=%s.", validation_id)
        return result

    def create_staged_output(self, validation_id, snapshot, preflight):
        logger.info("[INFO] Starting verified standalone audio synchronization for validation id=%s.", validation_id)
        extraction = self._extract_library_audio_track(validation_id, snapshot, preflight)
        reference = self._extract_reference_audio_track(validation_id, snapshot, preflight)
        upgrade_path = self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        library_path = self._checked_source_path(validation_id, "library", snapshot, preflight)
        work_dir = OUTPUT_ROOT / f"pair-validation-{int(validation_id)}"
        audio_output_dir = work_dir / "output" / "audio"
        plan_dir = work_dir / "plan"
        audio_output_dir.mkdir(parents=True, exist_ok=True)
        plan_dir.mkdir(parents=True, exist_ok=True)
        aligned_audio = audio_output_dir / f"mediasync-validation-{int(validation_id)}-spanish.mka"
        alignment_plan = plan_dir / "audio-alignment.json"
        for stale in (aligned_audio, alignment_plan):
            if stale.exists():
                stale.unlink()
        command = self._audio_sync_command(
            reference["output_path"], extraction["output_path"], dry_run=False,
            output_path=aligned_audio, alignment_plan_path=alignment_plan,
        )
        result = self._run(command, work_dir)
        self._checked_source_path(validation_id, "library", snapshot, preflight)
        self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        sync_result = self._single_sync_result(result)
        verification = (sync_result or {}).get("verification") or {}
        if result["exit_code"] != 0:
            raise RuntimeError(f"RedSync audio render failed ({result['exit_code']}): {(result.get('stderr') or result.get('stdout') or '')[-2000:]}")
        try:
            minimum_samples = int(sync_result.get("samples") or 0)
            render_residual = float(sync_result.get("residual_ms"))
            maximum_residual = float(os.getenv("MEDIASYNC_AUDIO_MAX_RESIDUAL_MS", "100"))
        except (AttributeError, TypeError, ValueError):
            minimum_samples, render_residual, maximum_residual = 0, float("inf"), 100.0
        if (
            not sync_result or not verification.get("passed") or minimum_samples < 4
            or render_residual > maximum_residual
            or not aligned_audio.is_file() or aligned_audio.stat().st_size <= 0
        ):
            raise RuntimeError("RedSync did not produce an audio file with a passing sync verification")
        if not alignment_plan.is_file() or alignment_plan.stat().st_size <= 0:
            raise RuntimeError("RedSync did not write the verified audio alignment plan")

        measured = (preflight.get("redsync_analysis") or {}).get("audio_alignment") or {}
        if measured:
            try:
                same_scale = abs(float(sync_result.get("scale")) - float(measured.get("scale"))) <= 0.0002
                same_offset = abs(float(sync_result.get("sync_ms")) - float(measured.get("sync_ms"))) <= 50
            except (TypeError, ValueError):
                same_scale = same_offset = False
            if not same_scale or not same_offset:
                raise RuntimeError("the measured audio map changed between review and verified rendering")

        output_dir = work_dir / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / f"mediasync-validation-{int(validation_id)}.mkv"
        if output.exists():
            output.unlink()
        command_mux = [
            "mkvmerge", "--ui-language", "en", "--no-date", "--output", str(output),
            upgrade_path,
            "--language", "0:spa", "--track-name", "0:Castellano sincronizado",
            "--default-track", "0:no", "--compression", "0:none", str(aligned_audio),
            "--language", "0:spa", "--track-name", "0:Castellano original (sin sincronizar)",
            "--default-track", "0:no", "--compression", "0:none", str(extraction["output_path"]),
            "--no-video", "--no-audio", "--no-chapters", "--no-global-tags", "--no-attachments",
            library_path,
        ]
        logger.info("[INFO] Muxing verified Spanish audio with upgrade tracks and library subtitles: validation_id=%s.", validation_id)
        logger.debug("[DEBUG] Verified-audio mkvmerge command: %r", command_mux)
        mux_result = subprocess.run(command_mux, check=False, capture_output=True, text=True, timeout=self.timeout, shell=False)
        # MKVToolNix returns 1 for warnings after completing the mux, 2 for errors.
        # Only the known MP3 preamble warning on the original copy is accepted here.
        import re
        mux_text = "\n".join((mux_result.stdout or "", mux_result.stderr or ""))
        warnings = [line.strip() for line in mux_text.splitlines() if line.lstrip().startswith("Warning:")]
        original_audio_path = str(extraction["output_path"])
        known_warnings = bool(warnings) and extraction.get("source_codec") == "mp3" and all(
            original_audio_path in warning and re.search(
                r"This audio track contains \d+ bytes of invalid data which were skipped before timestamp 00:00:00\.000000000\.",
                warning,
            )
            for warning in warnings
        )
        accepted_warning = mux_result.returncode == 1 and known_warnings
        if mux_result.returncode != 0 and not accepted_warning:
            logger.error("[ERROR] Verified-audio mux failed: validation_id=%s exit_code=%s output=%s.", validation_id, mux_result.returncode, mux_text[-2000:])
            raise RuntimeError(f"MKVToolNix mux failed ({mux_result.returncode}): {mux_text[-2000:]}")
        if not output.is_file() or output.stat().st_size <= 0:
            raise RuntimeError("MKVToolNix did not create a nonempty candidate")
        if accepted_warning:
            logger.warning("[WARNING] MKVToolNix skipped invalid MP3 preamble on original audio: validation_id=%s warnings=%s.", validation_id, warnings)
        logger.info("[INFO] RedSync candidate created for validation id=%s: path=%s size_bytes=%s.", validation_id, output, output.stat().st_size)
        return {
            "command": command_mux,
            "mux_exit_code": mux_result.returncode,
            "mux_warnings": warnings,
            "audio_sync_command": command,
            "audio_sync": result,
            "audio_sync_result": sync_result,
            "alignment_plan_path": str(alignment_plan.resolve()),
            "output_path": str(output.resolve()),
            "output_size_bytes": output.stat().st_size,
            "staging_directory": str(output_dir.resolve()),
            "audio_extraction": extraction,
            "reference_audio_extraction": reference,
            "aligned_audio_path": str(aligned_audio.resolve()),
            "library_source_path": library_path,
            "upgrade_source_path": upgrade_path,
            "selected_audio_stream_index": extraction["source_stream_index"],
            "subtitle_source_path": library_path,
            "recode_policy": "preserve upgrade tracks and original Spanish audio; add verified synchronized Spanish track as a separate track",
        }
