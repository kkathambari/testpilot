"""Target authorization, path safety, and environment policy checks (Section 10 & 11)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.domain.enums import EnvironmentKind, PolicyDeniedError

_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def sanitize_display_filename(filename: str) -> str:
    """Strip directory components and control characters from uploaded filenames."""
    base = Path(filename.replace("\\", "/")).name
    base = base.replace("\x00", "").strip()
    base = _UNSAFE_FILENAME_RE.sub("_", base)
    return (base[:180] or "upload.bin").lstrip(".") or "upload.bin"


def ensure_safe_child_path(root: Path, relative_key: str) -> Path:
    """Ensure a storage key resolves strictly within root (blocks traversal/symlinks)."""
    if not relative_key or ".." in relative_key or relative_key.startswith(("/", "\\")):
        raise PolicyDeniedError("Unsafe file path rejected.", code="path_traversal_denied")
    root_resolved = root.resolve()
    candidate = (root_resolved / relative_key).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise PolicyDeniedError(
            "Path escapes allowed storage root.", code="path_traversal_denied"
        ) from exc
    return candidate


def validate_environment_policy(
    kind: str,
    base_url: str,
    *,
    allow_production: bool = False,
) -> None:
    """Deny production/unknown targets in baseline execution policy."""
    if (
        kind in {EnvironmentKind.PRODUCTION.value, EnvironmentKind.UNKNOWN.value}
        and not allow_production
    ):
        raise PolicyDeniedError(
            "Production and unknown environments are blocked from automated execution in baseline mode.",
            code="environment_blocked",
        )
    if base_url:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise PolicyDeniedError(
                "Environment base_url must be a valid http(s) URL.", code="invalid_url"
            )


def canonical_json_sha256(payload: dict[str, Any]) -> str:
    """Compute stable SHA-256 hash over canonical JSON representation (for plan/scope approvals)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
