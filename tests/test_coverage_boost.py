"""High-impact unit & integration tests for tools, autotest, shrinkage, webhooks, and SDK."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel

from decision_engine.api import create_app
from decision_engine.sdk import DecisionEngineClient
from decision_engine.tools import invoke_code_tool, list_code_tools
from decision_engine.webhooks import deliver_webhook, verify_webhook_signature


class _StubPredictor:
    def predict(self, request: Any) -> dict[str, Any]:
        req = request if isinstance(request, dict) else request.model_dump()
        decisions: dict[str, Any] = {}
        for field, q in req["questions"].items():
            qtype = q.get("type", "noul")
            if qtype == "noul":
                decisions[field] = {
                    "type": "noul",
                    "decision": "yes",
                    "probabilities": {"yes": 0.9, "no": 0.1},
                }
            else:
                keys = list((q.get("criteria") or {"a": "A", "b": "B"}).keys())
                decisions[field] = {
                    "type": "choice",
                    "decision": keys[0],
                    "probabilities": {k: (0.9 if i == 0 else 0.1) for i, k in enumerate(keys)},
                }
        return {"model": "stub", "answers": decisions, "timing": {"total_ms": 1.0}}


def _make_client() -> TestClient:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    app = create_app(db_engine=engine, predictor=_StubPredictor())
    return TestClient(app)


def test_code_tools_catalog_and_invoke() -> None:
    tools = list_code_tools()
    names = {t.name for t in tools}
    assert {"ip_reputation", "echo"} <= names

    bad = invoke_code_tool("ip_reputation", {"ip": "185.220.101.4"})
    assert bad["output"]["is_tor_exit"] is True
    good = invoke_code_tool("ip_reputation", {"ip": "8.8.8.8"})
    assert good["output"]["is_tor_exit"] is False
    echoed = invoke_code_tool("echo", {"message": "hi"})
    assert echoed["output"] == {"echo": "hi"}

    client = _make_client()
    cat = client.get("/tools/catalog")
    assert cat.status_code == 200
    assert any(t["name"] == "echo" for t in cat.json())

    inv = client.post("/tools/echo/invoke", json={"params": {"message": "ok"}})
    assert inv.status_code == 200
    assert inv.json()["output"] == {"echo": "ok"}

    missing = client.post("/tools/does_not_exist/invoke", json={})
    assert missing.status_code == 404


def test_compile_dsl_shadow_and_autotest_with_auto_promote() -> None:
    client = _make_client()

    # Compile .de DSL
    dsl = """
pipeline dsl_triage:
  decide check:
    binary is_risky "Is this risky?"
"""
    comp = client.post("/pipelines/compile-dsl", json={"dsl": dsl})
    assert comp.status_code == 200
    spec = comp.json()
    assert spec["name"] == "dsl_triage"

    # Bad DSL -> 422
    assert client.post("/pipelines/compile-dsl", json={"dsl": "not valid dsl"}).status_code == 422

    # Save v1 and v2
    r1 = client.post("/pipelines", json=spec)
    assert r1.status_code == 201
    r2 = client.post("/pipelines", json={**spec, "version": 2})
    assert r2.status_code == 201

    # Configure shadow routing on v1 -> v2
    sh = client.patch("/pipelines/dsl_triage/1/shadow", json={"shadow_version": 2, "shadow_rate": 0.25})
    assert sh.status_code == 200
    assert sh.json()["shadow_version"] == 2
    assert sh.json()["shadow_rate"] == 0.25

    # Compare decisions endpoint
    cmp_r = client.post(
        "/pipelines/compare-decisions",
        json={
            "active_decisions": {"check": {"decisions": {"is_risky": "yes"}, "probabilities": {"is_risky": {"yes": 0.9, "no": 0.1}}}},
            "shadow_decisions": {"check": {"decisions": {"is_risky": "yes"}, "probabilities": {"is_risky": {"yes": 0.85, "no": 0.15}}}},
        },
    )
    assert cmp_r.status_code == 200
    assert cmp_r.json()["agreement_rate"] == 1.0

    # Seed golden EvalSamples and run Auto-Test with auto_promote=True
    for i in range(3):
        client.post(
            "/eval/samples",
            json={
                "dataset_name": "dsl_triage",
                "split": "golden",
                "request_payload": {"state": f"event #{i}"},
                "ground_truth": {"is_risky": "yes"},
                "prediction": {"is_risky": {"decision": "yes", "probabilities": {"yes": 0.9, "no": 0.1}}},
            },
        )

    at = client.post(
        "/pipelines/dsl_triage/2/autotest",
        json={"dataset_name": "dsl_triage", "min_accuracy": 0.8, "auto_promote": True},
    )
    assert at.status_code == 200
    data = at.json()
    assert data["passed"] is True
    assert data["accuracy"] == 1.0
    assert data["auto_promoted"] is True

    # Recalibrate with small sample -> Bayesian shrinkage prevents collapse to 0.25
    client.post(
        "/models",
        json={
            "name": "fp8-active",
            "checkpoint_path": "essobi/Intern-Decision-4B-FP8",
            "temperature": 1.55,
            "is_active": True,
        },
    )
    rec = client.post("/eval/recalibrate", json={"dataset_name": "dsl_triage", "apply_to_active_model": False})
    assert rec.status_code == 200
    assert rec.json()["fitted_temperature"] > 1.0


def test_webhook_real_http_delivery_and_api_log() -> None:
    received: list[tuple[bytes, str]] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            sig = self.headers.get("X-DecisionEngine-Signature", "")
            received.append((body, sig))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return None

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{port}/hook"
        res = deliver_webhook(
            target_url=url,
            event_type="job.completed",
            payload={"job_id": "123"},
            secret="top-secret",
        )
        assert res.delivered is True
        assert res.status_code == 200
        assert len(received) == 1
        body, sig = received[0]
        assert verify_webhook_signature(body, "top-secret", sig)

        client = _make_client()
        tr = client.post(
            "/webhooks/test",
            json={"target_url": url, "secret": "s1", "event_type": "decision.test", "payload": {"ok": True}},
        )
        assert tr.status_code == 200
        assert tr.json()["delivered"] is True

        deliveries = client.get("/webhooks/deliveries")
        assert deliveries.status_code == 200
        assert len(deliveries.json()) == 1
    finally:
        server.shutdown()


def test_python_sdk_client_methods() -> None:
    sdk = DecisionEngineClient(base_url="http://localhost:8000", api_key="k1")

    def _fake_urlopen(req: Any, timeout: float = 30.0) -> MagicMock:
        cm = MagicMock()
        cm.__enter__.return_value.read.return_value = json.dumps({"ok": True, "url": req.full_url}).encode()
        return cm

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        assert sdk.health()["ok"] is True
        assert sdk.predict(state="hi", questions={"q": {"type": "noul"}}, images=["a.png"])["ok"] is True
        assert sdk.submit_job(state="hi", questions={"q": {"type": "noul"}})["ok"] is True
        assert sdk.get_job("j1")["ok"] is True
        assert sdk.list_pipelines()["ok"] is True
        assert sdk.run_pipeline("p1", state="hi", images=["a.png"])["ok"] is True
        assert sdk.shadow_replay("p1", 2)["ok"] is True
        assert sdk.recalibrate(apply_to_active_model=False)["ok"] is True
        assert sdk.create_tenant("acme", pii_redaction_enabled=True, retention_days=30)["ok"] is True
