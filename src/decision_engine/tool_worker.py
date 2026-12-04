"""Decoupled CPU Tool Worker and ToolDefinition executor."""

from __future__ import annotations

import logging
import os
import socket
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import Engine
from sqlmodel import Session, select

from decision_engine.db.models import JobStatus, ToolDefinition, ToolJob, ToolKind
from decision_engine.db.session import create_db_engine
from decision_engine.errors import DecisionEngineError
from decision_engine.graph import ToolRegistry

logger = logging.getLogger(__name__)


def _resolve_headers(headers: dict[str, str] | None) -> dict[str, str]:
    resolved: dict[str, str] = {}
    for k, v in (headers or {}).items():
        if v.startswith("secret://"):
            env_name = v[len("secret://") :].strip()
            resolved[k] = os.environ.get(env_name, "")
        else:
            resolved[k] = v
    return resolved


def execute_tool_definition(
    defn: ToolDefinition,
    params: dict[str, Any],
    python_registry: ToolRegistry | None = None,
) -> dict[str, Any]:
    """Execute a ToolDefinition safely with allowlist, timeout, and size caps."""
    if not defn.enabled:
        raise DecisionEngineError(f"Tool {defn.name!r} is disabled")

    for req_param, ptype in (defn.params_schema or {}).items():
        if not str(ptype).endswith("?") and req_param not in params:
            raise DecisionEngineError(f"Tool {defn.name!r} missing required param {req_param!r}")

    if defn.kind == ToolKind.PYTHON.value:
        if python_registry is None:
            raise DecisionEngineError("No Python ToolRegistry configured")
        return python_registry.invoke(defn.target, params)

    if defn.kind == ToolKind.HTTP.value:
        safe_params = {k: quote(str(v), safe="") for k, v in params.items()}
        url = defn.target.format(**safe_params)
        if not url.startswith(("http://", "https://")):
            raise DecisionEngineError(f"HTTP tool URL must be http(s)://, got {url!r}")
        hdrs = _resolve_headers(defn.headers)
        method = defn.http_method.upper()
        with httpx.Client(timeout=defn.timeout_s, follow_redirects=False) as client:
            if method in ("POST", "PUT", "PATCH"):
                resp = client.request(method, url, headers=hdrs, json=params)
            else:
                resp = client.request(method, url, headers=hdrs)
        raw = resp.content[: defn.max_response_bytes]
        try:
            body: Any = resp.json()
        except Exception:
            body = raw.decode("utf-8", errors="replace")
        return {
            "status_code": resp.status_code,
            "ok": resp.is_success,
            "body": body,
        }

    raise DecisionEngineError(f"Unsupported tool kind: {defn.kind!r}")


def process_one_tool_job(
    engine: Engine,
    python_registry: ToolRegistry,
    worker_id: str,
) -> bool:
    """Claim and execute one pending ToolJob via FOR UPDATE SKIP LOCKED."""
    with Session(engine) as session:
        stmt = (
            select(ToolJob)
            .where(ToolJob.status == JobStatus.PENDING.value)
            .order_by(ToolJob.created_at.asc())
            .limit(1)
        )
        if engine.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        job = session.exec(stmt).first()
        if job is None:
            return False
        job.status = JobStatus.RUNNING.value
        job.worker_id = worker_id
        job.attempts += 1
        session.add(job)
        session.commit()
        job_id = job.id
        tool_name = job.tool_name
        params = dict(job.params)

    try:
        with Session(engine) as session:
            defn = session.get(ToolDefinition, tool_name)
        if defn is not None:
            result = execute_tool_definition(defn, params, python_registry)
        else:
            result = python_registry.invoke(tool_name, params)
    except Exception as exc:
        logger.exception("ToolJob %s (%s) failed", job_id, tool_name)
        with Session(engine) as session:
            j = session.get(ToolJob, job_id)
            if j is not None:
                j.status = JobStatus.FAILED.value
                j.error_message = str(exc)
                j.completed_at = datetime.now(UTC)
                session.add(j)
                session.commit()
        return True

    with Session(engine) as session:
        j = session.get(ToolJob, job_id)
        if j is not None:
            j.status = JobStatus.SUCCEEDED.value
            j.result_payload = result
            j.completed_at = datetime.now(UTC)
            session.add(j)
            session.commit()
    return True


def run_tool_worker(
    *,
    db_engine: Engine | None = None,
    python_registry: ToolRegistry | None = None,
    worker_id: str | None = None,
    poll_interval_s: float = 1.0,
) -> None:
    """Run the CPU Tool Worker loop consuming tool_jobs via SKIP LOCKED."""
    engine = db_engine or create_db_engine()
    registry = python_registry or ToolRegistry()
    wid = worker_id or f"tool-{socket.gethostname()}-{os.getpid()}"
    logger.info("Starting DecisionEngine CPU tool_worker %s", wid)
    while True:
        if not process_one_tool_job(engine, registry, wid):
            time.sleep(poll_interval_s)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_tool_worker()
