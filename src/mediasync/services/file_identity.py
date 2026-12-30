"""Portable media fingerprints for detecting changes between processing stages."""
import hashlib
from pathlib import Path

CHUNK_BYTES = 1024 * 1024
ALGORITHM = "sha256-sampled-v1"


def stat_signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def media_fingerprint(path):
    """Hash up to five evenly spaced chunks; this is not a full-file hash."""
    with Path(path).open("rb") as source:
        import os
        before = os.fstat(source.fileno())
        size = before.st_size
        last = max(0, size - CHUNK_BYTES)
        offsets = sorted({last * n // 4 for n in range(5)})
        digest = hashlib.sha256()
        digest.update(str(size).encode("ascii") + b"\0")
        for offset in offsets:
            source.seek(offset)
            data = source.read(CHUNK_BYTES)
            digest.update(str(offset).encode("ascii") + b"\0")
            digest.update(data)
        after = os.fstat(source.fileno())
        if stat_signature(before) != stat_signature(after):
            raise RuntimeError("media changed while computing its fingerprint")
    return {"algorithm": ALGORITHM, "digest": digest.hexdigest()}


def matches_report(path, report):
    """Compare portable metadata first and sample content when mount IDs differ."""
    info = Path(path).stat()
    if (info.st_size, info.st_mtime_ns) != (report.get("size_bytes"), report.get("modified_ns")):
        return False
    if (info.st_dev, info.st_ino) == (report.get("stat_device"), report.get("stat_inode")):
        return True
    fingerprint = report.get("content_fingerprint") or {}
    return fingerprint.get("algorithm") == ALGORITHM and media_fingerprint(path) == fingerprint
