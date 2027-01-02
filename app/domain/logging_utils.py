"""Structured sanitized JSON logging with correlation context (Phase 2.5)."""

from __future__ import annotations

import contextvars
import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.policy.redaction import SanitizingLogFilter, redact_text

_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
_job_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("job_id", default="")
_project_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("project_id", default="")


def set_correlation_context(
    *,
    request_id: str | None = None,
    job_id: str | None = None,
    project_id: str | None = None,
) -> None:
    if request_id is not None:
        _request_id_var.set(request_id)
    if job_id is not None:
        _job_id_var.set(job_id)
    if project_id is not None:
        _project_id_var.set(project_id)


def clear_correlation_context() -> None:
    _request_id_var.set("")
    _job_id_var.set("")
    _project_id_var.set("")


class StructuredJsonFormatter(logging.Formatter):
    """Emits single-line JSON log records with correlation IDs and sanitized messages."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "request_id": getattr(record, "request_id", "") or _request_id_var.get(),
            "job_id": getattr(record, "job_id", "") or _job_id_var.get(),
            "project_id": getattr(record, "project_id", "") or _project_id_var.get(),
        }
        duration_ms = getattr(record, "duration_ms", None)
        if duration_ms is not None:
            payload["duration_ms"] = int(duration_ms)
        error_category = getattr(record, "error_category", "")
        if error_category:
            payload["error_category"] = str(error_category)
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else ""
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


def install_structured_logging(level: int = logging.INFO) -> None:
    """Configure testpilot.* loggers with structured JSON output and secret redaction."""
    root = logging.getLogger("testpilot")
    root.setLevel(level)
    if not any(isinstance(f, SanitizingLogFilter) for f in root.filters):
        root.addFilter(SanitizingLogFilter())
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter())
        handler.addFilter(SanitizingLogFilter())
        root.addHandler(handler)
    else:
        for h in root.handlers:
            if not any(isinstance(f, SanitizingLogFilter) for f in h.filters):
                h.addFilter(SanitizingLogFilter())
