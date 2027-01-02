"""Atomic local file storage with opaque keys, SHA-256 hashing, and traversal protection."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from app.domain.time_utils import new_id
from app.policy.scope import ensure_safe_child_path


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_bytes_atomic(root: Path, project_id: str, extension: str, data: bytes) -> tuple[str, str]:
    """Store bytes under an opaque project-scoped key using temp-write + atomic rename.

    Returns (storage_key, sha256).
    """
    safe_ext = extension.lower().lstrip(".")
    safe_ext = "".join(ch for ch in safe_ext if ch.isalnum())[:12] or "bin"
    rel_key = f"{project_id}/{new_id()}.{safe_ext}"
    dest = ensure_safe_child_path(root, rel_key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{new_id()}.tmp")
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return rel_key, compute_sha256(data)


def read_bytes_safe(root: Path, storage_key: str) -> bytes:
    path = ensure_safe_child_path(root, storage_key)
    if not path.is_file():
        raise FileNotFoundError("Stored file not found.")
    return path.read_bytes()


def delete_file_safe(root: Path, storage_key: str) -> None:
    path = ensure_safe_child_path(root, storage_key)
    if path.is_file():
        path.unlink(missing_ok=True)


def secure_delete_file(root: Path, storage_key: str) -> bool:
    """Best-effort overwrite-then-unlink deletion for local evidence files.

    Caveat: On SSDs with wear leveling or copy-on-write filesystems, single-pass overwrite
    cannot guarantee physical flash erasure; pair with OS full-disk encryption (BitLocker).
    """
    path = ensure_safe_child_path(root, storage_key)
    if not path.is_file():
        return False
    size = path.stat().st_size
    if size > 0:
        try:
            with open(path, "r+b") as handle:
                remaining = size
                zero_chunk = b"\x00" * 65536
                while remaining > 0:
                    n = min(len(zero_chunk), remaining)
                    handle.write(zero_chunk[:n])
                    remaining -= n
                handle.flush()
                os.fsync(handle.fileno())
        except OSError:
            pass
    path.unlink(missing_ok=True)
    return True


def cleanup_orphan_temp_files(root: Path) -> int:
    """Remove leftover .tmp files from interrupted writes on startup."""
    removed = 0
    if not root.exists():
        return 0
    for item in root.rglob("*.tmp"):
        if item.is_file():
            try:
                item.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    return removed
