"""Tests for Enterprise Phases 3-5: tenancy, RBAC, PII redaction, shadow metrics, webhooks."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel

from decision_engine.api import create_app
from decision_engine.redaction import redact_pii
from decision_engine.telemetry import compare_decision_maps, kl_divergence
from decision_engine.webhooks import sign_webhook_payload, verify_webhook_signature


def _make_client() -> TestClient:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    app = create_app(db_engine=engine)
    return TestClient(app)


def test_pii_redaction_and_preview() -> None:
    sample = {
        "email": "alice@example.com",
        "ssn": "123-45-6789",
        "token": "sk-1234567890abcdef",
        "nested": ["Call 415-555-1234"],
    }
    out = redact_pii(sample)
    assert out["email"] == "[REDACTED_EMAIL]"
    assert out["ssn"] == "[REDACTED_SSN]"
    assert out["token"] == "[REDACTED_SECRET]"
    assert "[REDACTED_PHONE]" in out["nested"][0]


def test_tenants_api_keys_and_retention() -> None:
    client = _make_client()
    r = client.post(
        "/tenants",
        json={"name": "acme-corp", "pii_redaction_enabled": True, "retention_days": 30},
    )
    assert r.status_code == 200
    tenant_id = r.json()["id"]

    kr = client.post(
        f"/tenants/{tenant_id}/api-keys",
        json={"name": "ci-bot", "role": "operator"},
    )
    assert kr.status_code == 200
    key_data = kr.json()
    assert key_data["api_key"].startswith("de_")

    listed = client.get(f"/tenants/{tenant_id}/api-keys")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert "api_key" not in listed.json()[0]

    rev = client.delete(f"/api-keys/{key_data['id']}")
    assert rev.status_code == 200
    assert rev.json()["is_active"] is False

    purge = client.post("/admin/retention/purge", json={"retention_days": 30})
    assert purge.status_code == 200
    assert purge.json()["retention_days"] == 30


def test_shadow_kl_and_metrics() -> None:
    assert kl_divergence({"yes": 0.9, "no": 0.1}, {"yes": 0.9, "no": 0.1}) < 1e-6
    assert kl_divergence({"yes": 0.9, "no": 0.1}, {"yes": 0.1, "no": 0.9}) > 1.0

    cmp_res = compare_decision_maps(
        {"d1": {"decisions": {"flag": "yes"}, "probabilities": {"flag": {"yes": 0.9, "no": 0.1}}}},
        {"d1": {"decisions": {"flag": "no"}, "probabilities": {"flag": {"yes": 0.2, "no": 0.8}}}},
    )
    assert cmp_res["compared_fields"] == 1
    assert cmp_res["agreement_rate"] == 0.0
    assert cmp_res["mean_kl_divergence"] > 0.5

    client = _make_client()
    m = client.get("/metrics")
    assert m.status_code == 200
    assert "decision_engine_tenants_total" in m.text
    assert "decision_engine_webhooks_total" in m.text


def test_webhook_hmac_signature() -> None:
    body = b'{"event":"job.completed"}'
    sig = sign_webhook_payload(body, "super-secret")
    assert sig.startswith("sha256=")
    assert verify_webhook_signature(body, "super-secret", sig)
    assert not verify_webhook_signature(body, "wrong-secret", sig)
