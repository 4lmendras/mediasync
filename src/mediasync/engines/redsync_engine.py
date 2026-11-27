"""Pinned RedSync v0.2.2 command adapter.

The first invocation is always a dry-run. A real remux requires the separately
recorded approve_sync decision and writes only to an isolated staging folder.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path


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

    def _command(self, validation_id, snapshot, dry_run):
        library, upgrade = self._sources(snapshot)
        work_dir = OUTPUT_ROOT / f"pair-validation-{int(validation_id)}"
        plan_dir = work_dir / "plan"
        output_dir = work_dir / "output"
        destination = plan_dir if dry_run else output_dir
        destination.mkdir(parents=True, exist_ok=True)
        command = [
            self.binary,
            "--video", upgrade["media_path"],
            "--audio", library["media_path"],
            "--subs", library["media_path"],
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
            raise FileNotFoundError(f"RedSync binary not found: {self.binary}")
        result = subprocess.run(
            command,
            cwd=work_dir,
            check=False,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            shell=False,
        )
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

    def analyze(self, validation_id, snapshot):
        command, work_dir, _ = self._command(validation_id, snapshot, dry_run=True)
        result = self._run(command, work_dir)
        result.update({"status": "ok" if result["exit_code"] == 0 and result["json_result"] is not None else "error", "command": command, "dry_run": True})
        if result["status"] == "error" and not result.get("stderr"):
            result["error"] = result.get("json_parse_error") or "RedSync dry-run returned a non-zero exit code"
        return result

    def create_staged_output(self, validation_id, snapshot):
        command, work_dir, output_dir = self._command(validation_id, snapshot, dry_run=False)
        result = self._run(command, work_dir)
        if result["exit_code"] != 0:
            raise RuntimeError(f"RedSync mux failed ({result['exit_code']}): {(result.get('stderr') or result.get('stdout') or '')[-2000:]}")
        output = output_dir / f"mediasync-validation-{int(validation_id)}.mkv"
        if not output.is_file() or output.stat().st_size <= 0:
            candidates = [p for p in output_dir.glob("*.mkv") if p.is_file() and p.stat().st_size > 0]
            if len(candidates) != 1:
                raise RuntimeError("RedSync reported success but the staging folder does not contain exactly one output MKV")
            output = candidates[0]
        return {
            "command": command,
            "redsync": result,
            "output_path": str(output.resolve()),
            "output_size_bytes": output.stat().st_size,
            "staging_directory": str(output_dir.resolve()),
        }
