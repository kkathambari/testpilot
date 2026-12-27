"""Unit/integration tests for durable job queue, idempotency, cancellation, and worker errors."""

from __future__ import annotations

from typing import Any

import pytest
from app.ai.provider import MockProvider
from app.config import Settings
from app.db.models import Job, Project
from app.db.session import get_session_factory
from app.domain.enums import JobKind, JobState, NotFoundError
from app.jobs.queue import (
    claim_next_job,
    enqueue_job,
    mark_job_failed,
    mark_job_progress,
    mark_job_succeeded,
    request_cancel_job,
)
from app.jobs.worker import execute_job


class _ExplodingProvider(MockProvider):
    def generate_structured(self, **_kwargs: Any) -> Any:
        raise RuntimeError("boom secret-internal-detail")


@pytest.mark.integration
def test_job_queue_idempotency_claim_and_cancel(temp_settings: Settings) -> None:
    del temp_settings
    with get_session_factory()() as session:
        proj = Project(name="Job Proj", key="JOBP")
        session.add(proj)
        session.commit()
        session.refresh(proj)

        j1 = enqueue_job(
            session,
            project_id=proj.id,
            kind=JobKind.ANALYZE.value,
            input_ref={"source_ids": []},
            idempotency_key="idem-1",
            request_id="req-1",
        )
        j1_dup = enqueue_job(
            session,
            project_id=proj.id,
            kind=JobKind.ANALYZE.value,
            input_ref={"source_ids": []},
            idempotency_key="idem-1",
        )
        assert j1.id == j1_dup.id

        # Claim enforces max_active_jobs=1
        claimed = claim_next_job(session, "worker-1", max_active_jobs=1)
        assert claimed is not None
        assert claimed.id == j1.id
        assert claimed.state == JobState.RUNNING.value

        j2 = enqueue_job(
            session,
            project_id=proj.id,
            kind=JobKind.GENERATE_CASES.value,
            input_ref={},
        )
        assert claim_next_job(session, "worker-2", max_active_jobs=1) is None

        # Progress + cancel running job
        mark_job_progress(session, j1.id, 55, "Halfway")
        canceled_running = request_cancel_job(session, j1.id, project_id=proj.id)
        assert canceled_running.cancel_requested is True
        assert canceled_running.progress_message == "Cancellation requested"

        # Cancel queued job transitions immediately
        canceled_queued = request_cancel_job(session, j2.id, project_id=proj.id)
        assert canceled_queued.state == JobState.CANCELED.value

        # Wrong project rejected
        with pytest.raises(NotFoundError):
            request_cancel_job(session, j1.id, project_id="other-project")

        mark_job_succeeded(session, j1.id, {"done": True})
        assert session.get(Job, j1.id).state == JobState.SUCCEEDED.value  # type: ignore[union-attr]
        mark_job_failed(session, j2.id, "err", "safe message")
        assert session.get(Job, j2.id).state == JobState.FAILED.value  # type: ignore[union-attr]


@pytest.mark.integration
def test_worker_execute_job_error_and_cancel_paths(temp_settings: Settings) -> None:
    provider = MockProvider(temp_settings)
    with get_session_factory()() as session:
        proj = Project(name="Worker Proj", key="WRKP")
        session.add(proj)
        session.commit()
        session.refresh(proj)

        # Missing project scope
        j_no_proj = enqueue_job(session, project_id=None, kind=JobKind.ANALYZE.value, input_ref={})
        res1 = execute_job(session, j_no_proj, provider)
        assert res1["error_code"] == "missing_project_scope"
        assert session.get(Job, j_no_proj.id).state == JobState.FAILED.value  # type: ignore[union-attr]

        # Unsupported Phase 3 job kind
        j_auto = enqueue_job(
            session, project_id=proj.id, kind=JobKind.AUTOMATION_RUN.value, input_ref={}
        )
        res2 = execute_job(session, j_auto, provider)
        assert res2["error_code"] == "capability_unavailable"

        # Pre-canceled job
        j_cancel = enqueue_job(
            session, project_id=proj.id, kind=JobKind.ANALYZE.value, input_ref={}
        )
        j_cancel.cancel_requested = True
        session.commit()
        res3 = execute_job(session, j_cancel, provider)
        assert res3 == {"canceled": True}
        assert session.get(Job, j_cancel.id).state == JobState.CANCELED.value  # type: ignore[union-attr]

        # Unexpected exception rolls back safely and hides raw detail
        j_boom = enqueue_job(
            session,
            project_id=proj.id,
            kind=JobKind.MENTOR_ANSWER.value,
            input_ref={"session_id": "missing", "question": "hi"},
        )
        res4 = execute_job(session, j_boom, _ExplodingProvider(temp_settings))
        assert res4["error_code"] == "not_found"  # missing chat session fails safely
        failed = session.get(Job, j_boom.id)
        assert failed is not None
        assert "secret-internal-detail" not in failed.error_message
