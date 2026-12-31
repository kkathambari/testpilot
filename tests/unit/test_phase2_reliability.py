"""Unit tests for Phase 2 reliability: standardized outcomes, structured logging & bounded retries."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import mock_open, patch

import pytest
from app.db.session import check_db_integrity, get_session_factory
from app.domain.enums import JobState
from app.domain.logging_utils import (
    StructuredJsonFormatter,
    clear_correlation_context,
    set_correlation_context,
)
from app.domain.outcomes import (
    StandardizedOutcome,
    classify_error_category,
    is_product_defect_outcome,
    is_successful_outcome,
    normalize_outcome,
)
from app.jobs.queue import enqueue_job, mark_job_failed, mark_job_succeeded, requeue_job_bounded
from app.policy.memory import _read_linux_telemetry


@pytest.mark.unit
def test_standardized_outcome_semantics() -> None:
    assert normalize_outcome("pass") == StandardizedOutcome.PASS
    assert normalize_outcome("failed") == StandardizedOutcome.FAIL
    assert normalize_outcome("canceled") == StandardizedOutcome.CANCELLED
    assert normalize_outcome("cancelled") == StandardizedOutcome.CANCELLED
    assert normalize_outcome("interrupted") == StandardizedOutcome.ERROR
    assert normalize_outcome("observed") == StandardizedOutcome.OBSERVED
    assert normalize_outcome("mystery_status") == StandardizedOutcome.INCONCLUSIVE

    # Only FAIL is a product defect; infra/scope/observed are NEVER defects
    assert is_product_defect_outcome("fail") is True
    for non_defect in (
        "pass",
        "blocked",
        "error",
        "skipped",
        "inconclusive",
        "observed",
        "cancelled",
    ):
        assert is_product_defect_outcome(non_defect) is False

    # Only PASS counts as success; observed/inconclusive NEVER count as pass
    assert is_successful_outcome("pass") is True
    for non_pass in (
        "fail",
        "blocked",
        "error",
        "skipped",
        "inconclusive",
        "observed",
        "cancelled",
    ):
        assert is_successful_outcome(non_pass) is False

    assert classify_error_category("assertion") == StandardizedOutcome.FAIL
    assert classify_error_category("scope") == StandardizedOutcome.BLOCKED
    assert classify_error_category("timeout") == StandardizedOutcome.ERROR
    assert classify_error_category("canceled") == StandardizedOutcome.CANCELLED


@pytest.mark.unit
def test_structured_json_formatter_correlation_and_redaction() -> None:
    fmt = StructuredJsonFormatter()
    set_correlation_context(request_id="req-123", job_id="job-456", project_id="proj-789")
    try:
        rec = logging.LogRecord(
            "testpilot.api",
            logging.INFO,
            "",
            1,
            "Request done token=SUPER_SECRET_TOKEN_1234",
            (),
            None,
        )
        rec.duration_ms = 42  # type: ignore[attr-defined]
        rec.error_category = "none"  # type: ignore[attr-defined]
        line = fmt.format(rec)
        parsed = json.loads(line)
        assert parsed["request_id"] == "req-123"
        assert parsed["job_id"] == "job-456"
        assert parsed["project_id"] == "proj-789"
        assert parsed["duration_ms"] == 42
        assert "SUPER_SECRET_TOKEN_1234" not in parsed["message"]
    finally:
        clear_correlation_context()


@pytest.mark.unit
def test_linux_proc_meminfo_telemetry_parser() -> None:
    meminfo = "MemTotal:       8000000 kB\nMemAvailable:   2000000 kB\n"
    status = "Name:\tpython\nVmRSS:\t  102400 kB\n"
    m_open = mock_open(read_data=meminfo)
    s_open = mock_open(read_data=status)

    def _dispatch(path: str, *_args: object, **_kwargs: object):
        return m_open() if "meminfo" in str(path) else s_open()

    with patch("builtins.open", side_effect=_dispatch):
        data = _read_linux_telemetry()
    assert data["used_pct"] == 75
    assert data["python_rss_mb"] == 100.0
    assert data["total_gb"] > 7.0


@pytest.mark.integration
def test_bounded_job_retries_and_db_integrity(
    client: object,
    auth_headers: dict[str, str],
) -> None:
    del client, auth_headers
    sf = get_session_factory()
    with sf() as db:
        assert check_db_integrity(db) is True
        # Idempotent enqueue returns same row
        j1 = enqueue_job(
            db, project_id=None, kind="analyze", input_ref={"x": 1}, idempotency_key="idem-k1"
        )
        j2 = enqueue_job(
            db, project_id=None, kind="analyze", input_ref={"x": 1}, idempotency_key="idem-k1"
        )
        assert j1.id == j2.id

        # Bounded retries: max_retries=2
        mark_job_failed(db, j1.id, "timeout", "Timed out")
        r1 = requeue_job_bounded(db, j1.id, max_retries=2)
        assert r1.state == JobState.QUEUED.value
        assert r1.input_ref_json["_retry_count"] == 1

        mark_job_failed(db, j1.id, "timeout", "Timed out again")
        r2 = requeue_job_bounded(db, j1.id, max_retries=2)
        assert r2.state == JobState.QUEUED.value
        assert r2.input_ref_json["_retry_count"] == 2

        mark_job_failed(db, j1.id, "timeout", "Third failure")
        r3 = requeue_job_bounded(db, j1.id, max_retries=2)
        assert r3.state == JobState.FAILED.value  # No more retries!

        # Succeeded jobs are NEVER requeued
        mark_job_succeeded(db, j1.id, {"ok": True})
        r4 = requeue_job_bounded(db, j1.id, max_retries=5)
        assert r4.state == JobState.SUCCEEDED.value
        _ = Path  # satisfy unused check if needed
