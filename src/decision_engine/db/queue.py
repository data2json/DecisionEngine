"""PostgreSQL SKIP LOCKED job queue and LISTEN/NOTIFY helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session, select

from decision_engine.db.models import DecisionAuditLog, DecisionJob, JobStatus

NOTIFY_CHANNEL = "decision_jobs"


def enqueue_job(
    session: Session,
    request_payload: dict[str, Any],
    *,
    priority: int = 0,
    notify: bool = True,
) -> DecisionJob:
    """Insert a pending job and optionally emit a PostgreSQL NOTIFY."""
    job = DecisionJob(
        status=JobStatus.PENDING.value,
        priority=priority,
        request_payload=request_payload,
    )
    session.add(job)
    session.flush()
    if notify and session.bind is not None and session.bind.dialect.name == "postgresql":
        session.exec(
            text("SELECT pg_notify(:channel, :payload)"),
            params={"channel": NOTIFY_CHANNEL, "payload": str(job.id)},
        )
    session.commit()
    session.refresh(job)
    return job


def claim_next_jobs(session: Session, worker_id: str, limit: int = 8) -> list[DecisionJob]:
    """Claim up to `limit` pending jobs using FOR UPDATE SKIP LOCKED."""
    stmt = (
        select(DecisionJob)
        .where(DecisionJob.status == JobStatus.PENDING.value)
        .order_by(DecisionJob.priority.desc(), DecisionJob.created_at.asc())
        .limit(limit)
    )
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    jobs = list(session.exec(stmt).all())
    if not jobs:
        return []

    now = datetime.now(UTC)
    for job in jobs:
        job.status = JobStatus.RUNNING.value
        job.worker_id = worker_id
        job.attempts += 1
        job.started_at = now
        session.add(job)
    session.commit()
    for job in jobs:
        session.refresh(job)
    return jobs


def claim_next_job(session: Session, worker_id: str) -> DecisionJob | None:
    """Claim the highest-priority pending job using FOR UPDATE SKIP LOCKED."""
    claimed = claim_next_jobs(session, worker_id=worker_id, limit=1)
    return claimed[0] if claimed else None


def complete_job(
    session: Session,
    job_id: UUID,
    response_payload: dict[str, Any],
) -> DecisionJob:
    """Mark a job succeeded and write an append-only audit log entry."""
    job = session.get(DecisionJob, job_id)
    if job is None:
        raise KeyError(f"Job {job_id} not found")
    job.status = JobStatus.SUCCEEDED.value
    job.response_payload = response_payload
    job.completed_at = datetime.now(UTC)
    session.add(job)

    audit = DecisionAuditLog(
        job_id=job.id,
        model=str(response_payload.get("model", "unknown")),
        request_payload=job.request_payload,
        response_payload=response_payload,
        timing=response_payload.get("timing"),
        calibration=response_payload.get("calibration"),
    )
    session.add(audit)
    session.commit()
    session.refresh(job)
    return job


def fail_job(session: Session, job_id: UUID, error_message: str) -> DecisionJob:
    """Mark a job failed with an error message."""
    job = session.get(DecisionJob, job_id)
    if job is None:
        raise KeyError(f"Job {job_id} not found")
    job.status = JobStatus.FAILED.value
    job.error_message = error_message
    job.completed_at = datetime.now(UTC)
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def reclaim_stale_jobs(
    session: Session,
    *,
    stale_after_seconds: int = 300,
    max_attempts: int = 3,
) -> tuple[int, int]:
    """Re-queue or dead-letter jobs stuck in 'running' beyond stale_after_seconds.

    Returns (requeued_count, dead_lettered_count).
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=stale_after_seconds)
    stmt = select(DecisionJob).where(
        DecisionJob.status == JobStatus.RUNNING.value,
        DecisionJob.started_at < cutoff,
    )
    stale = list(session.exec(stmt).all())
    requeued = 0
    dead_lettered = 0
    now = datetime.now(UTC)
    for job in stale:
        if job.attempts >= max_attempts:
            job.status = JobStatus.FAILED.value
            job.error_message = f"Dead-lettered after {job.attempts} attempts (worker timeout)."
            job.completed_at = now
            dead_lettered += 1
        else:
            job.status = JobStatus.PENDING.value
            job.worker_id = None
            job.started_at = None
            requeued += 1
        session.add(job)
    if stale:
        session.commit()
    return requeued, dead_lettered
