"""Domain helpers for UTC timestamps, timezone formatting, and UUIDs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def new_id() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_local(dt: datetime | None, timezone_name: str = "Asia/Kolkata") -> str:
    if dt is None:
        return ""
    aware = ensure_utc(dt)
    assert aware is not None
    return aware.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M:%S %Z")
