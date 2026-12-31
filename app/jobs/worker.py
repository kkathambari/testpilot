"""Single-worker durable job processor (run standalone via `python -m app.jobs.worker`)."""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
from typing import Any

from sqlalchemy.orm import Session

from app.ai.provider import AIProvider, build_provider
from app.config import Settings, get_settings
from app.db.models import Job
from app.db.session import get_session_factory, init_db
from app.domain.enums import AppError, JobKind, JobState
from app.domain.logging_utils import clear_correlation_context, set_correlation_context
from app.domain.time_utils import utc_now
from app.jobs.queue import (
    claim_next_job,
    mark_job_failed,
    mark_job_progress,
    mark_job_succeeded,
    recover_interrupted_jobs,
    requeue_job_bounded,
)
from app.services.ai_tasks import (
    run_analyze_task,
    run_bug_draft_task,
    run_generate_cases_task,
    run_mentor_answer_task,
)

RETRYABLE_ERROR_CODES = frozenset(
    {
        "timeout",
        "network_error",
        "ollama_timeout",
        "ollama_unreachable",
        "provider_transient",
        "worker_interrupted",
    }
)
DEFAULT_MAX_JOB_RETRIES = 2

logger = logging.getLogger("testpilot.worker")


def execute_job(
    session: Session,
    job: Job,
    provider: AIProvider,
) -> dict[str, Any]:
    """Execute one claimed job safely; never exposes raw stack traces."""
    job_id = job.id
    project_id = job.project_id
    set_correlation_context(
        job_id=job_id, project_id=project_id or "", request_id=job.request_id or ""
    )
    try:
        if job.cancel_requested:
            job.state = JobState.CANCELED.value
            job.progress_message = "Canceled"
            job.finished_at = utc_now()
            session.commit()
            return {"canceled": True}

        if project_id is None:
            raise AppError("Job is missing project scope.", code="missing_project_scope")

        mark_job_progress(session, job_id, 25, f"Running {job.kind}")
        if job.kind == JobKind.ANALYZE.value:
            output = run_analyze_task(
                session, provider, project_id=project_id, job_id=job_id, payload=job.input_ref_json
            )
        elif job.kind == JobKind.GENERATE_CASES.value:
            output = run_generate_cases_task(
                session, provider, project_id=project_id, job_id=job_id, payload=job.input_ref_json
            )
        elif job.kind == JobKind.DRAFT_BUG.value:
            output = run_bug_draft_task(
                session, provider, project_id=project_id, job_id=job_id, payload=job.input_ref_json
            )
        elif job.kind == JobKind.MENTOR_ANSWER.value:
            output = run_mentor_answer_task(
                session, provider, project_id=project_id, job_id=job_id, payload=job.input_ref_json
            )
        else:
            raise AppError(
                f"Job kind '{job.kind}' is not enabled in Phase 1.",
                code="capability_unavailable",
                status_code=503,
            )

        session.refresh(job)
        if job.cancel_requested:
            job.state = JobState.CANCELED.value
            job.progress_message = "Canceled during execution"
            job.finished_at = utc_now()
            session.commit()
            return {"canceled": True}

        mark_job_succeeded(session, job_id, output)
        return output
    except AppError as exc:
        session.rollback()
        mark_job_failed(session, job_id, exc.code, exc.message)
        if exc.code in RETRYABLE_ERROR_CODES:
            retried = requeue_job_bounded(
                session, job_id, project_id=project_id, max_retries=DEFAULT_MAX_JOB_RETRIES
            )
            if retried.state == JobState.QUEUED.value:
                return {"error_code": exc.code, "requeued": True}
        return {"error_code": exc.code, "requeued": False}
    except Exception:
        session.rollback()
        logger.exception("Unhandled error in job %s", job_id)
        mark_job_failed(
            session,
            job_id,
            "internal_job_error",
            "An unexpected error occurred while running the job. Check local logs and retry.",
        )
        return {"error_code": "internal_job_error"}
    finally:
        clear_correlation_context()


def run_worker_loop(settings: Settings | None = None, *, poll_seconds: float = 1.0) -> None:
    cfg = settings or get_settings()
    init_db(cfg)
    provider = build_provider(cfg)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    stop_flag = {"stop": False}

    def _handle_stop(_signum: int, _frame: Any) -> None:
        stop_flag["stop"] = True

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    session_factory = get_session_factory()
    with session_factory() as session:
        recovered = recover_interrupted_jobs(session, lease_seconds=cfg.job_lease_seconds)
        if recovered:
            logger.warning("Recovered %d interrupted job(s) on worker startup.", recovered)

    logger.info("TestPilot worker %s started (provider=%s).", worker_id, provider.name)
    while not stop_flag["stop"]:
        with session_factory() as session:
            job = claim_next_job(session, worker_id, max_active_jobs=cfg.max_active_jobs)
            if job is not None:
                logger.info("Executing job %s (%s)", job.id, job.kind)
                execute_job(session, job, provider)
                continue
        time.sleep(poll_seconds)
    logger.info("TestPilot worker %s stopped cleanly.", worker_id)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run_worker_loop()
