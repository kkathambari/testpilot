"""Durable job queue helpers: enqueue, atomic claim, heartbeat, cancel, and crash recovery."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.orm import Session

from app.db.models import Job
from app.domain.enums import JobState, NotFoundError
from app.domain.time_utils import utc_now


def enqueue_job(
    session: Session,
    *,
    project_id: str | None,
    kind: str,
    input_ref: dict[str, Any],
    idempotency_key: str | None = None,
    request_id: str = "",
) -> Job:
    if idempotency_key:
        existing = session.execute(
            select(Job).where(
                Job.project_id == project_id,
                Job.kind == kind,
                Job.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    job = Job(
        project_id=project_id,
        kind=kind,
        state=JobState.QUEUED.value,
        idempotency_key=idempotency_key,
        input_ref_json=input_ref,
        progress=0,
        progress_message="Queued",
        request_id=request_id,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def recover_interrupted_jobs(session: Session, *, lease_seconds: int = 240) -> int:
    """Mark any stale running jobs as interrupted on startup (never auto-repeats external actions)."""
    cutoff = utc_now() - timedelta(seconds=lease_seconds)
    result = session.execute(
        update(Job)
        .where(
            Job.state == JobState.RUNNING.value,
            (Job.heartbeat_at.is_(None)) | (Job.heartbeat_at < cutoff),
        )
        .values(
            state=JobState.INTERRUPTED.value,
            error_code="worker_interrupted",
            error_message=(
                "Job was interrupted before completion. Review state and retry manually if safe."
            ),
            finished_at=utc_now(),
            updated_at=utc_now(),
        )
    )
    session.commit()
    return int(result.rowcount or 0) if isinstance(result, CursorResult) else 0


def claim_next_job(session: Session, worker_id: str, *, max_active_jobs: int = 1) -> Job | None:
    """Atomically claim the oldest queued job if active count < max_active_jobs."""
    active_count = int(
        session.execute(
            select(func.count(Job.id)).where(Job.state == JobState.RUNNING.value)
        ).scalar_one()
    )
    if active_count >= max_active_jobs:
        return None

    candidate = session.execute(
        select(Job)
        .where(Job.state == JobState.QUEUED.value, Job.cancel_requested.is_(False))
        .order_by(Job.created_at.asc())
        .limit(1)
    ).scalar_one_or_none()
    if candidate is None:
        return None

    now = utc_now()
    updated = session.execute(
        update(Job)
        .where(Job.id == candidate.id, Job.state == JobState.QUEUED.value)
        .values(
            state=JobState.RUNNING.value,
            lease_owner=worker_id,
            heartbeat_at=now,
            started_at=now,
            progress=10,
            progress_message="Running",
            updated_at=now,
        )
    )
    session.commit()
    if not isinstance(updated, CursorResult) or not updated.rowcount:
        return None
    session.refresh(candidate)
    return candidate


def mark_job_progress(session: Session, job_id: str, progress: int, message: str) -> None:
    session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(
            progress=max(0, min(100, progress)),
            progress_message=message[:255],
            heartbeat_at=utc_now(),
            updated_at=utc_now(),
        )
    )
    session.commit()


def mark_job_succeeded(session: Session, job_id: str, output_ref: dict[str, Any]) -> None:
    now = utc_now()
    session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(
            state=JobState.SUCCEEDED.value,
            output_ref_json=output_ref,
            progress=100,
            progress_message="Completed",
            heartbeat_at=now,
            finished_at=now,
            updated_at=now,
        )
    )
    session.commit()


def mark_job_failed(session: Session, job_id: str, error_code: str, error_message: str) -> None:
    now = utc_now()
    session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(
            state=JobState.FAILED.value,
            error_code=error_code[:64],
            error_message=error_message[:1000],
            progress_message="Failed",
            heartbeat_at=now,
            finished_at=now,
            updated_at=now,
        )
    )
    session.commit()


def request_cancel_job(session: Session, job_id: str, *, project_id: str | None = None) -> Job:
    job = session.get(Job, job_id)
    if job is None or (project_id is not None and job.project_id != project_id):
        raise NotFoundError("Job not found.")
    now = utc_now()
    job.cancel_requested = True
    if job.state == JobState.QUEUED.value:
        job.state = JobState.CANCELED.value
        job.progress_message = "Canceled before start"
        job.finished_at = now
    elif job.state == JobState.RUNNING.value:
        job.progress_message = "Cancellation requested"
    job.updated_at = now
    session.commit()
    session.refresh(job)
    return job


def requeue_job_bounded(
    session: Session,
    job_id: str,
    *,
    project_id: str | None = None,
    max_retries: int = 2,
) -> Job:
    """Safely requeue a failed or interrupted job up to max_retries; never double-runs active/succeeded."""
    job = session.get(Job, job_id)
    if job is None or (project_id is not None and job.project_id != project_id):
        raise NotFoundError("Job not found.")
    if job.state not in {JobState.FAILED.value, JobState.INTERRUPTED.value}:
        return job
    ref = dict(job.input_ref_json or {})
    attempts = int(ref.get("_retry_count") or 0)
    if attempts >= max_retries:
        return job
    ref["_retry_count"] = attempts + 1
    now = utc_now()
    job.input_ref_json = ref
    job.state = JobState.QUEUED.value
    job.cancel_requested = False
    job.error_code = ""
    job.error_message = ""
    job.progress = 0
    job.progress_message = f"Queued (retry {attempts + 1}/{max_retries})"
    job.lease_owner = None
    job.finished_at = None
    job.updated_at = now
    session.commit()
    session.refresh(job)
    return job


def serialize_job(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "project_id": job.project_id,
        "kind": job.kind,
        "state": job.state,
        "progress": job.progress,
        "progress_message": job.progress_message,
        "output": job.output_ref_json,
        "cancel_requested": job.cancel_requested,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "request_id": job.request_id,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
    }
