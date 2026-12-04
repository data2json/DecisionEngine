"""Async GPU worker claiming PostgreSQL jobs via SKIP LOCKED + LISTEN/NOTIFY."""

from __future__ import annotations

import logging
import os
import select
import socket
import threading
import time
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import Engine
from sqlmodel import Session

from decision_engine.db.models import DecisionAuditLog, DecisionJob, JobStatus
from decision_engine.db.queue import (
    NOTIFY_CHANNEL,
    claim_next_job,
    claim_next_jobs,
    complete_job,
    fail_job,
    reclaim_stale_jobs,
)
from decision_engine.db.session import create_db_engine
from decision_engine.models import DecisionRequest

logger = logging.getLogger(__name__)


class Predictor(Protocol):
    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]: ...


def process_one_job(engine: Engine, predictor: Predictor, worker_id: str) -> bool:
    """Claim and execute a single pending job. Returns True if a job was processed."""
    with Session(engine) as session:
        job = claim_next_job(session, worker_id=worker_id)
        if job is None:
            return False
        job_id = job.id
        payload = job.request_payload

    try:
        result = predictor.predict(payload)
    except Exception as exc:
        logger.exception("Job %s failed", job_id)
        with Session(engine) as session:
            fail_job(session, job_id, str(exc))
        return True

    with Session(engine) as session:
        complete_job(session, job_id, result)
    return True


def process_batch_jobs(
    engine: Engine,
    batch_engine: Any,
    worker_id: str,
    *,
    max_batch_size: int = 8,
) -> int:
    """Claim up to `max_batch_size` jobs and execute them via ContinuousBatchEngine."""
    with Session(engine) as session:
        jobs = claim_next_jobs(session, worker_id=worker_id, limit=max_batch_size)
        if not jobs:
            return 0
        claimed = [(job.id, job.request_payload) for job in jobs]

    futs = [(job_id, batch_engine.submit(payload)) for job_id, payload in claimed]
    now = datetime.now(UTC)
    with Session(engine) as session:
        for job_id, fut in futs:
            job = session.get(DecisionJob, job_id)
            if job is None:
                continue
            try:
                result = fut.result()
            except Exception as exc:
                logger.exception("Job %s failed", job_id)
                job.status = JobStatus.FAILED.value
                job.error_message = str(exc)
                job.completed_at = now
                session.add(job)
            else:
                job.status = JobStatus.SUCCEEDED.value
                job.response_payload = result
                job.completed_at = now
                session.add(job)
                session.add(
                    DecisionAuditLog(
                        job_id=job.id,
                        model=str(result.get("model", "unknown")),
                        request_payload=job.request_payload,
                        response_payload=result,
                        timing=result.get("timing"),
                        calibration=result.get("calibration"),
                    )
                )
        session.commit()
    return len(claimed)


def _start_internal_infer_server(batch_engine: Any, port: int = 8001) -> None:
    """Expose internal POST /infer on ContinuousBatchEngine for low-latency sync requests."""
    import uvicorn
    from fastapi import FastAPI, HTTPException

    infer_app = FastAPI(title="DecisionEngine GPU Worker Internal")

    @infer_app.get("/health")
    def infer_health() -> dict[str, str]:
        return {"status": "ok"}

    @infer_app.post("/infer")
    async def infer(request: dict[str, Any]) -> dict[str, Any]:
        try:
            return await batch_engine.predict(request)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    def _serve() -> None:
        uvicorn.run(infer_app, host="0.0.0.0", port=port, log_level="warning")

    threading.Thread(target=_serve, daemon=True, name="gpu-worker-http").start()
    logger.info("Started internal GPU inference server on 0.0.0.0:%d", port)


def run_worker(
    *,
    db_engine: Engine | None = None,
    predictor: Predictor | None = None,
    worker_id: str | None = None,
    poll_timeout_s: float = 0.25,
    max_batch_size: int = 16,
    max_batch_tokens: int = 4096,
    max_wait_ms: float = 15.0,
) -> None:
    """Run the GPU worker loop using ContinuousBatchEngine + SKIP LOCKED + LISTEN/NOTIFY."""
    engine = db_engine or create_db_engine()
    wid = worker_id or f"{socket.gethostname()}-{os.getpid()}"

    batch_engine: Any = None
    if predictor is None:
        checkpoint = os.environ.get("MODEL_CHECKPOINT")
        if not checkpoint:
            raise RuntimeError("MODEL_CHECKPOINT must be set to run the GPU worker")
        from decision_engine.continuous import ContinuousBatchEngine
        from decision_engine.engine import HFDecisionEngine

        hf_engine = HFDecisionEngine(
            checkpoint,
            calibration_path=os.environ.get("CALIBRATION_PATH") or None,
        )
        batch_engine = ContinuousBatchEngine(
            hf_engine,
            max_batch_size=max_batch_size,
            max_batch_tokens=max_batch_tokens,
            max_wait_ms=max_wait_ms,
        )
        infer_port = int(os.environ.get("GPU_WORKER_PORT", "8001"))
        if infer_port > 0:
            _start_internal_infer_server(batch_engine, port=infer_port)

    logger.info("Starting DecisionEngine worker %s (continuous_batch=%s)", wid, batch_engine is not None)
    raw_conn = engine.raw_connection()
    try:
        if engine.dialect.name == "postgresql":
            raw_conn.autocommit = True
            with raw_conn.cursor() as cur:
                cur.execute(f"LISTEN {NOTIFY_CHANNEL};")

        last_reap = 0.0
        while True:
            now_mono = time.monotonic()
            if now_mono - last_reap >= 60.0:
                with Session(engine) as session:
                    requeued, dead = reclaim_stale_jobs(session)
                    if requeued or dead:
                        logger.warning(
                            "Reclaimed stale jobs: requeued=%d dead_lettered=%d",
                            requeued,
                            dead,
                        )
                last_reap = now_mono

            if batch_engine is not None:
                while process_batch_jobs(engine, batch_engine, wid, max_batch_size=max_batch_size) > 0:
                    pass
            else:
                assert predictor is not None
                while process_one_job(engine, predictor, wid):
                    pass

            if engine.dialect.name == "postgresql":
                driver_conn = getattr(raw_conn, "driver_connection", raw_conn)
                if hasattr(driver_conn, "notifies"):
                    for _ in driver_conn.notifies(timeout=poll_timeout_s, stop_after=1):
                        break
                else:
                    select.select([driver_conn], [], [], poll_timeout_s)
            else:
                time.sleep(poll_timeout_s)
    finally:
        raw_conn.close()
        if batch_engine is not None:
            batch_engine.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker()
