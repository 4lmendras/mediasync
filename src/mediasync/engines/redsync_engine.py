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
        info = path.stat()
        expected = (report.get("stat_device"), report.get("stat_inode"), report.get("size_bytes"), report.get("modified_ns"))
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != expected:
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

    def analyze(self, validation_id, snapshot, preflight):
        logger.info("[INFO] Starting RedSync dry-run for validation id=%s.", validation_id)
        extraction = self._extract_library_audio_track(validation_id, snapshot, preflight)
        video_path = self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        subtitle_path = extraction["source_path"]
        command, work_dir, _ = self._command(validation_id, snapshot, dry_run=True, audio_path=extraction["output_path"], subtitle_path=subtitle_path, video_path=video_path)
        result = self._run(command, work_dir)
        self._checked_source_path(validation_id, "library", snapshot, preflight)
        self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        result.update({"status": "ok" if result["exit_code"] == 0 and result["json_result"] is not None else "error", "command": command, "dry_run": True})
        result["audio_extraction"] = extraction
        result["selected_audio_stream_index"] = extraction["source_stream_index"]
        result["subtitle_source_path"] = subtitle_path
        if result["status"] == "error" and not result.get("stderr"):
            result["error"] = result.get("json_parse_error") or "RedSync dry-run returned a non-zero exit code"
        logger.info("[INFO] RedSync dry-run result for validation id=%s: status=%s.", validation_id, result["status"])
        if result.get("json_parse_error"):
            logger.error("[ERROR] RedSync JSON output could not be parsed for validation id=%s.", validation_id)
        return result

    def create_staged_output(self, validation_id, snapshot, preflight):
        logger.info("[INFO] Starting approved RedSync synchronization for validation id=%s.", validation_id)
        extraction = self._extract_library_audio_track(validation_id, snapshot, preflight)
        video_path = self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        subtitle_path = extraction["source_path"]
        command, work_dir, output_dir = self._command(validation_id, snapshot, dry_run=False, audio_path=extraction["output_path"], subtitle_path=subtitle_path, video_path=video_path)
        result = self._run(command, work_dir)
        self._checked_source_path(validation_id, "library", snapshot, preflight)
        self._checked_source_path(validation_id, "upgrade", snapshot, preflight)
        if result["exit_code"] != 0:
            raise RuntimeError(f"RedSync mux failed ({result['exit_code']}): {(result.get('stderr') or result.get('stdout') or '')[-2000:]}")
        output = output_dir / f"mediasync-validation-{int(validation_id)}.mkv"
        if not output.is_file() or output.stat().st_size <= 0:
            candidates = [p for p in output_dir.glob("*.mkv") if p.is_file() and p.stat().st_size > 0]
            if len(candidates) != 1:
                raise RuntimeError("RedSync reported success but the staging folder does not contain exactly one output MKV")
            output = candidates[0]
        logger.info("[INFO] RedSync candidate created for validation id=%s: path=%s size_bytes=%s.", validation_id, output, output.stat().st_size)
        return {
            "command": command,
            "redsync": result,
            "output_path": str(output.resolve()),
            "output_size_bytes": output.stat().st_size,
            "staging_directory": str(output_dir.resolve()),
            "audio_extraction": extraction,
            "selected_audio_stream_index": extraction["source_stream_index"],
            "subtitle_source_path": subtitle_path,
            "recode_policy": "stream_copy_only; AC3 source audio is never replaced by a recode",
        }
