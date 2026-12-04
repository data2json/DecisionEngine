"""Tests for content-addressed media store, SQLModel queue/worker, and FastAPI service."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlmodel import Session, select

from decision_engine.api import create_app
from decision_engine.db import (
    DecisionAuditLog,
    MediaAsset,
    create_db_engine,
    init_db,
)
from decision_engine.errors import MediaError
from decision_engine.media import ContentAddressedMediaStore
from decision_engine.models import DecisionRequest
from decision_engine.worker import process_one_job


def _tiny_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color=(12, 34, 56)).save(buf, format="PNG")
    return buf.getvalue()


class _StubPredictor:
    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        req = (
            request
            if isinstance(request, DecisionRequest)
            else DecisionRequest.model_validate(request)
        )
        answers: dict[str, Any] = {}
        for name, q in req.questions.items():
            if q.type == "noul":
                answers[name] = {
                    "type": "noul",
                    "probabilities": {"no": 0.2, "yes": 0.8},
                    "confidence": 0.8,
                    "decision": "yes",
                    "noul": 0.8,
                    "source": "local",
                }
        return {
            "model": "stub-model",
            "answers": answers,
            "usage": {"output_tokens": len(answers), "decision_count": len(answers)},
            "backend": "hf",
            "timing": {"inference_ms": 1.23},
        }


def test_media_store_deduplicates_and_rejects_local_paths(tmp_path: Path) -> None:
    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(db_engine)
    store = ContentAddressedMediaStore(cache_dir=tmp_path / "cache")

    png = _tiny_png_bytes()
    data_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")

    with Session(db_engine) as session:
        first = store.ingest_uri(data_uri, session=session)
        second = store.store_bytes(png, session=session)
        assert first.sha256 == second.sha256
        assert first.cache_path.is_file()
        assert first.width == 4 and first.height == 4
        assets = session.exec(select(MediaAsset)).all()
        assert len(assets) == 1

    with pytest.raises(MediaError):
        store.ingest_uri("/etc/passwd")
    with pytest.raises(MediaError):
        store.ingest_uri("../escape.png")


def test_fastapi_sync_predict_async_jobs_and_upload(tmp_path: Path) -> None:
    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'api.db'}")
    init_db(db_engine)
    store = ContentAddressedMediaStore(cache_dir=tmp_path / "cache")
    predictor = _StubPredictor()
    app = create_app(db_engine=db_engine, predictor=predictor, media_store=store)
    client = TestClient(app)

    assert client.get("/health").json() == {"status": "ok", "model_ready": True}

    payload = {
        "state": "Refund requested.",
        "questions": {"refund": {"type": "noul", "instructions": "Refund?"}},
    }

    # Sync /predict
    resp = client.post("/predict", json=payload)
    assert resp.status_code == 200
    assert resp.json()["answers"]["refund"]["decision"] == "yes"

    # Async /jobs + worker
    submit = client.post("/jobs", json=payload)
    assert submit.status_code == 202
    job_id = submit.json()["job_id"]
    assert client.get(f"/jobs/{job_id}").json()["status"] == "pending"

    assert process_one_job(db_engine, predictor, worker_id="test-worker") is True
    assert process_one_job(db_engine, predictor, worker_id="test-worker") is False

    status_resp = client.get(f"/jobs/{job_id}").json()
    assert status_resp["status"] == "succeeded"
    assert status_resp["response"]["answers"]["refund"]["decision"] == "yes"

    # Audit log has both sync and async entries
    with Session(db_engine) as session:
        audits = session.exec(select(DecisionAuditLog)).all()
        assert len(audits) == 2

    # Multipart media upload
    upload = client.post(
        "/media/upload",
        files={"file": ("tiny.png", _tiny_png_bytes(), "image/png")},
    )
    assert upload.status_code == 200
    assert len(upload.json()["sha256"]) == 64


def test_registry_and_eval_endpoints(tmp_path: Path) -> None:
    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'registry.db'}")
    init_db(db_engine)
    app = create_app(db_engine=db_engine, media_store=ContentAddressedMediaStore(tmp_path / "c"))
    client = TestClient(app)

    # 1-node Pipeline CRUD (unified replacement for SchemaRegistry)
    pipeline_body = {
        "name": "refund_triage",
        "entry": "decide",
        "description": "Initial refund pipeline",
        "nodes": [
            {
                "id": "decide",
                "type": "decision",
                "questions": {"refund": {"type": "noul", "instructions": "Refund?"}},
            }
        ],
        "edges": [],
    }
    r = client.post("/pipelines", json=pipeline_body)
    assert r.status_code == 201
    assert r.json()["name"] == "refund_triage"
    assert r.json()["version"] == 1
    assert len(client.get("/pipelines", params={"name": "refund_triage"}).json()) == 1

    # ModelConfigRegistry CRUD + activation
    m1 = client.post(
        "/models",
        json={
            "name": "intern-4b-bf16",
            "checkpoint_path": "internlm/Intern-Decision-4B",
            "temperature": 1.0,
            "is_active": True,
        },
    )
    assert m1.status_code == 201
    m2 = client.post(
        "/models",
        json={
            "name": "intern-4b-fp8",
            "checkpoint_path": "/models/intern-4b-fp8",
            "temperature": 0.9,
            "is_active": False,
        },
    )
    assert m2.status_code == 201
    assert len(client.get("/models", params={"active_only": True}).json()) == 1

    act = client.patch("/models/intern-4b-fp8/activate")
    assert act.status_code == 200
    assert act.json()["is_active"] is True
    assert client.get("/models/intern-4b-bf16").json()["is_active"] is False

    # EvalSample CRUD
    sample = client.post(
        "/eval/samples",
        json={
            "dataset_name": "refund_bench",
            "split": "val",
            "request_payload": {"state": "Item arrived broken.", "questions": {}},
            "ground_truth": {"refund": "yes"},
            "model": "intern-4b-fp8",
        },
    )
    assert sample.status_code == 201
    sample_id = sample.json()["id"]
    listed = client.get("/eval/samples", params={"dataset_name": "refund_bench", "split": "val"})
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert client.get(f"/eval/samples/{sample_id}").json()["ground_truth"] == {"refund": "yes"}


def test_dict_state_metrics_api_key_and_stale_reaper(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from decision_engine.db.models import DecisionJob, JobStatus
    from decision_engine.db.queue import reclaim_stale_jobs

    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'hardening.db'}")
    init_db(db_engine)
    app = create_app(
        db_engine=db_engine,
        predictor=_StubPredictor(),
        media_store=ContentAddressedMediaStore(tmp_path / "m"),
        api_key="secret-token",
    )
    client = TestClient(app)

    # /health and /metrics are open; /predict requires API key
    assert client.get("/health").status_code == 200
    assert "decision_engine_jobs_total" in client.get("/metrics").text

    payload = {
        "state": {"ticket_id": 42, "issue": "Cracked screen"},
        "questions": {"refund": {"type": "noul", "instructions": "Refund?"}},
    }
    assert client.post("/predict", json=payload).status_code == 401
    ok = client.post("/predict", json=payload, headers={"X-API-Key": "secret-token"})
    assert ok.status_code == 200
    assert ok.json()["answers"]["refund"]["decision"] == "yes"

    # Stale job reaper: 1 requeued (attempts=1), 1 dead-lettered (attempts=3)
    old_time = datetime.now(UTC) - timedelta(seconds=600)
    with Session(db_engine) as session:
        j1 = DecisionJob(
            status=JobStatus.RUNNING.value,
            request_payload=payload,
            attempts=1,
            started_at=old_time,
        )
        j2 = DecisionJob(
            status=JobStatus.RUNNING.value,
            request_payload=payload,
            attempts=3,
            started_at=old_time,
        )
        session.add(j1)
        session.add(j2)
        session.commit()
        requeued, dead = reclaim_stale_jobs(session, stale_after_seconds=300, max_attempts=3)
        assert (requeued, dead) == (1, 1)


def test_workbench_ui_schema_invoke_and_cli(tmp_path: Path) -> None:
    from decision_engine.cli import main as cli_main

    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'workbench.db'}")
    init_db(db_engine)
    app = create_app(
        db_engine=db_engine,
        predictor=_StubPredictor(),
        media_store=ContentAddressedMediaStore(tmp_path / "m"),
    )
    client = TestClient(app)

    # Workbench UI + root redirect
    assert client.get("/", follow_redirects=False).status_code == 307
    ui = client.get("/ui")
    assert ui.status_code == 200
    assert "DecisionEngine Workbench" in ui.text

    # CLI + unified /pipelines against TestClient
    assert cli_main(["health"], client=client) == 0
    reg = client.post(
        "/pipelines",
        json={
            "name": "triage",
            "entry": "decide",
            "nodes": [
                {
                    "id": "decide",
                    "type": "decision",
                    "questions": {"refund": {"type": "noul", "instructions": "Refund?"}},
                }
            ],
            "edges": [],
        },
    )
    assert reg.status_code == 201
    run_res = client.post("/pipelines/triage/run", json={"state": '{"id": 1}'})
    assert run_res.status_code == 200
    assert "decide" in run_res.json()["decisions"]
    assert cli_main(["audit", "--limit", "5"], client=client) == 0
    assert client.get("/jobs").status_code == 200
