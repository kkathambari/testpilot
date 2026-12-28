"""Strictly in-memory staging Playwright auth state store (v1.1.0).

Security guarantees:
- Lives ONLY in process RAM; never written to SQLite, disk, logs, screenshots, or exports.
- Keyed strictly by (project_id, environment_id) so cookies/localStorage never leak across projects or envs.
- Refuses 'production' and 'unknown' environments unconditionally.
- Exposes metadata only (has_saved_state, saved_at, cookie_count, origin_count, expires_at).
- Auto-evicts expired entries on TTL (default 4 hours) and wipes completely on shutdown/emergency cleanup.
"""

from __future__ import annotations

import atexit
import copy
import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from app.domain.enums import PolicyDeniedError
from app.domain.time_utils import utc_now

ALLOWED_AUTH_STATE_ENV_KINDS = frozenset({"local", "dev", "qa", "staging"})
DEFAULT_AUTH_STATE_TTL_SECONDS = 4 * 3600


@dataclass(frozen=True)
class _StoredAuthEntry:
    storage_state: dict[str, Any]
    saved_at_iso: str
    expires_at_iso: str
    expires_at_mono: float
    cookie_count: int
    origin_count: int


def _validate_env_kind(env_kind: str) -> None:
    normalized = (env_kind or "").strip().lower()
    if normalized not in ALLOWED_AUTH_STATE_ENV_KINDS:
        raise PolicyDeniedError(
            f"Reusable auth state is prohibited for environment kind '{normalized or 'unknown'}'. "
            "Only non-production (local, dev, qa, staging) environments are permitted.",
            code="auth_state_env_denied",
        )


class AuthStateStore:
    """Thread-safe RAM-only store for Playwright context.storage_state() snapshots."""

    def __init__(self, default_ttl_seconds: int = DEFAULT_AUTH_STATE_TTL_SECONDS) -> None:
        self._lock = threading.Lock()
        self._default_ttl_seconds = max(60, int(default_ttl_seconds))
        self._entries: dict[tuple[str, str], _StoredAuthEntry] = {}

    def _evict_if_expired_locked(self, key: tuple[str, str]) -> _StoredAuthEntry | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if time.monotonic() >= entry.expires_at_mono:
            self._entries.pop(key, None)
            return None
        return entry

    def save(
        self,
        project_id: str,
        environment_id: str,
        storage_state: dict[str, Any],
        *,
        env_kind: str,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Store a deep copy of Playwright storage_state in memory; return metadata only."""
        _validate_env_kind(env_kind)
        if not isinstance(storage_state, dict):
            raise ValueError("storage_state must be a dictionary.")

        raw_cookies = storage_state.get("cookies")
        raw_origins = storage_state.get("origins")
        cookies = copy.deepcopy(raw_cookies) if isinstance(raw_cookies, list) else []
        origins = copy.deepcopy(raw_origins) if isinstance(raw_origins, list) else []
        snapshot = {"cookies": cookies, "origins": origins}

        ttl = max(60, int(ttl_seconds if ttl_seconds is not None else self._default_ttl_seconds))
        now_dt = utc_now()
        exp_dt = now_dt + timedelta(seconds=ttl)
        entry = _StoredAuthEntry(
            storage_state=snapshot,
            saved_at_iso=now_dt.isoformat(),
            expires_at_iso=exp_dt.isoformat(),
            expires_at_mono=time.monotonic() + ttl,
            cookie_count=len(cookies),
            origin_count=len(origins),
        )
        key = (project_id, environment_id)
        with self._lock:
            self._entries[key] = entry
        return self._format_metadata(entry)

    def get(
        self,
        project_id: str,
        environment_id: str,
        *,
        env_kind: str | None = None,
    ) -> dict[str, Any] | None:
        """Return a deep copy of non-expired storage_state or None."""
        if env_kind is not None:
            _validate_env_kind(env_kind)
        key = (project_id, environment_id)
        with self._lock:
            entry = self._evict_if_expired_locked(key)
            if entry is None:
                return None
            return copy.deepcopy(entry.storage_state)

    def get_metadata(self, project_id: str, environment_id: str) -> dict[str, Any]:
        """Return safe non-secret metadata only (never cookie or localStorage values)."""
        key = (project_id, environment_id)
        with self._lock:
            entry = self._evict_if_expired_locked(key)
            if entry is None:
                return self._empty_metadata()
            return self._format_metadata(entry)

    def clear(self, project_id: str, environment_id: str) -> bool:
        """Immediately erase saved auth state for (project_id, environment_id)."""
        key = (project_id, environment_id)
        with self._lock:
            return self._entries.pop(key, None) is not None

    def clear_all(self) -> int:
        """Wipe all saved in-memory auth states (shutdown / emergency cleanup)."""
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            return count

    @staticmethod
    def _empty_metadata() -> dict[str, Any]:
        return {
            "has_saved_state": False,
            "saved_at": None,
            "cookie_count": 0,
            "origin_count": 0,
            "expires_at": None,
        }

    @staticmethod
    def _format_metadata(entry: _StoredAuthEntry) -> dict[str, Any]:
        return {
            "has_saved_state": True,
            "saved_at": entry.saved_at_iso,
            "cookie_count": entry.cookie_count,
            "origin_count": entry.origin_count,
            "expires_at": entry.expires_at_iso,
        }


auth_state_store = AuthStateStore()
atexit.register(auth_state_store.clear_all)
