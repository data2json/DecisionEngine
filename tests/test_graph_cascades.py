"""Tests for Decision Cascade Graphs (extract -> decision -> tool -> decision)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from decision_engine.api import create_app
from decision_engine.db import create_db_engine, init_db
from decision_engine.errors import DecisionEngineError
from decision_engine.graph import DecisionGraphSpec, GraphRunner, ToolRegistry
from decision_engine.media import ContentAddressedMediaStore
from decision_engine.models import DecisionRequest


class _CascadeStubPredictor:
    """Stub predictor that selects ip_reputation tool, then blocks if tor_exit is True."""

    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        req = (
            request
            if isinstance(request, DecisionRequest)
            else DecisionRequest.model_validate(request)
        )
        answers: dict[str, Any] = {}
        for name, q in req.questions.items():
            if q.type == "choice" and "ip_reputation" in q.criteria:
                answers[name] = {
                    "type": "choice",
                    "probabilities": {"ip_reputation": 0.96, "noop": 0.04},
                    "confidence": 0.96,
                    "decision": "ip_reputation",
                    "source": "local",
                }
            elif q.type == "noul":
                is_tor = (
                    isinstance(req.state, dict)
                    and req.state.get("tool_outputs", {}).get("enrich", {}).get("tor_exit") is True
                )
                decision = "yes" if is_tor else "no"
                p_yes = 0.98 if is_tor else 0.05
                answers[name] = {
                    "type": "noul",
                    "probabilities": {"no": 1.0 - p_yes, "yes": p_yes},
                    "confidence": max(p_yes, 1.0 - p_yes),
                    "decision": decision,
                    "noul": p_yes,
                    "source": "local",
                }
        return {
            "model": "cascade-stub",
            "answers": answers,
            "usage": {"output_tokens": len(answers), "decision_count": len(answers)},
            "backend": "hf",
            "timing": {"inference_ms": 1.0},
        }


def _sample_security_graph() -> dict[str, Any]:
    return {
        "name": "ip_triage_cascade",
        "version": 1,
        "entry": "extract_ip",
        "nodes": [
            {
                "id": "extract_ip",
                "type": "extract",
                "extractors": [{"target": "ip", "kind": "ipv4"}],
            },
            {
                "id": "pick_tool",
                "type": "decision",
                "questions": {
                    "tool": {
                        "type": "choice",
                        "instructions": "Which enrichment tool should run?",
                        "criteria": {
                            "ip_reputation": "Look up IP reputation.",
                            "noop": "No enrichment needed.",
                        },
                    }
                },
            },
            {
                "id": "enrich",
                "type": "tool",
                "tool_from": "decisions.pick_tool.tool.decision",
                "params": {"ip": "extracted.ip"},
            },
            {
                "id": "final_action",
                "type": "decision",
                "questions": {
                    "block_session": {
                        "type": "noul",
                        "instructions": "Should we block this session?",
                    }
                },
            },
        ],
        "edges": [
            {
                "source": "extract_ip",
                "target": "pick_tool",
                "when": [{"path": "extracted.ip", "op": "exists", "value": True}],
            },
            {
                "source": "pick_tool",
                "target": "enrich",
                "when": [{"path": "decisions.pick_tool.tool.decision", "op": "!=", "value": "noop"}],
            },
            {"source": "enrich", "target": "final_action", "when": []},
        ],
    }


def test_extract_decision_tool_cascade_end_to_end() -> None:
    registry = ToolRegistry()
    registry.register("ip_reputation", lambda ip: {"ip": ip, "tor_exit": ip.startswith("185.")})

    graph = DecisionGraphSpec.model_validate(_sample_security_graph())
    runner = GraphRunner(_CascadeStubPredictor(), registry)
    trace = runner.run(graph, "Suspicious login from 185.220.101.4 on account #4821")

    assert trace.extracted == {"ip": "185.220.101.4"}
    assert trace.tool_outputs["enrich"] == {"ip": "185.220.101.4", "tor_exit": True}
    assert trace.decisions["final_action"]["block_session"]["decision"] == "yes"
    assert [s.node_id for s in trace.steps] == ["extract_ip", "pick_tool", "enrich", "final_action"]


def test_graph_rejects_cycles_and_unallowlisted_tools() -> None:
    with pytest.raises(ValueError, match="acyclic"):
        DecisionGraphSpec.model_validate(
            {
                "name": "bad_cycle",
                "entry": "a",
                "nodes": [
                    {"id": "a", "type": "extract", "extractors": [{"target": "ip", "kind": "ipv4"}]},
                    {"id": "b", "type": "extract", "extractors": [{"target": "em", "kind": "email"}]},
                ],
                "edges": [
                    {"source": "a", "target": "b"},
                    {"source": "b", "target": "a"},
                ],
            }
        )

    graph = DecisionGraphSpec.model_validate(_sample_security_graph())
    runner = GraphRunner(_CascadeStubPredictor(), ToolRegistry())  # empty allowlist
    with pytest.raises(DecisionEngineError, match="allowlisted"):
        runner.run(graph, "Login from 185.220.101.4")


def test_graphs_rest_endpoints(tmp_path: Path) -> None:
    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'graphs.db'}")
    init_db(db_engine)
    registry = ToolRegistry()
    registry.register("ip_reputation", lambda ip: {"ip": ip, "tor_exit": True})
    app = create_app(
        db_engine=db_engine,
        predictor=_CascadeStubPredictor(),
        media_store=ContentAddressedMediaStore(tmp_path / "m"),
        tool_registry=registry,
    )
    client = TestClient(app)

    assert "ip_reputation" in client.get("/tools").json()
    reg = client.post("/pipelines", json=_sample_security_graph())
    assert reg.status_code == 201
    assert len(client.get("/pipelines").json()) == 1

    run = client.post(
        "/pipelines/ip_triage_cascade/run",
        json={"state": "Login from 185.220.101.4"},
    )
    assert run.status_code == 200
    body = run.json()
    assert body["extracted"]["ip"] == "185.220.101.4"
    assert body["decisions"]["final_action"]["block_session"]["decision"] == "yes"

    # Register v2 (draft), replay v1 runs in shadow mode, then promote v2 -> active
    v2 = _sample_security_graph()
    v2["version"] = 2
    r_v2 = client.post("/pipelines", json=v2)
    assert r_v2.status_code == 201
    assert r_v2.json()["status"] == "draft"

    replay = client.post(
        "/pipelines/ip_triage_cascade/2/replay",
        json={"source_version": 1, "limit": 10, "replay_recorded_tools": True},
    )
    assert replay.status_code == 200
    rep = replay.json()
    assert rep["replayed_runs"] == 1
    assert rep["compared_fields"] == 2
    assert rep["agreement_rate"] == 1.0
    assert rep["diffs"] == []

    prom = client.patch(
        "/pipelines/ip_triage_cascade/2/promote",
        json={"target_status": "active"},
    )
    assert prom.status_code == 200
    assert prom.json()["status"] == "active"
    graphs = {g["version"]: g["status"] for g in client.get("/pipelines").json()}
    assert graphs == {1: "archived", 2: "active"}


def test_hitl_review_queue_and_eval_feedback_loop(tmp_path: Path) -> None:
    class _LowConfPredictor:
        def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
            return {
                "model": "low-conf-stub",
                "answers": {
                    "refund": {
                        "type": "noul",
                        "probabilities": {"no": 0.45, "yes": 0.55},
                        "confidence": 0.55,
                        "decision": "yes",
                        "noul": 0.55,
                        "source": "local",
                    }
                },
                "usage": {"output_tokens": 1, "decision_count": 1},
                "backend": "hf",
                "timing": {"inference_ms": 1.0},
            }

    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'reviews.db'}")
    init_db(db_engine)
    app = create_app(
        db_engine=db_engine,
        predictor=_LowConfPredictor(),
        media_store=ContentAddressedMediaStore(tmp_path / "m"),
    )
    client = TestClient(app)

    r = client.post(
        "/predict",
        json={
            "state": "Ambiguous refund request.",
            "questions": {"refund": {"type": "noul", "instructions": "Refund?"}},
        },
    )
    assert r.status_code == 200

    reviews = client.get("/reviews", params={"status": "open"}).json()
    assert len(reviews) == 1
    assert reviews[0]["confidence"] == pytest.approx(0.55)
    assert "decision_engine_reviews_open 1" in client.get("/metrics").text

    resolved = client.post(
        f"/reviews/{reviews[0]['id']}/resolve",
        json={"action": "override", "override_label": "no", "reviewer_id": "alice"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "overridden"
    assert "decision_engine_reviews_open 0" in client.get("/metrics").text

    # Automatically fed into EvalSample -> recalibrate T
    evals = client.get("/eval/samples", params={"dataset_name": "production_review"}).json()
    assert len(evals) == 1
    assert evals[0]["ground_truth"] == {"refund": "no"}

    recal = client.post("/eval/recalibrate", json={"dataset_name": "production_review"})
    assert recal.status_code == 200
    assert recal.json()["num_fields"] == 1
    assert recal.json()["fitted_temperature"] > 0.0


def test_all_example_de_files_compile_and_cli_run(tmp_path: Path) -> None:
    from decision_engine.cli import main as cli_main
    from decision_engine.dsl import compile_dsl_file, lint_dsl_file
    from decision_engine.tools import list_code_tools

    known = {t.name: t for t in list_code_tools()}
    examples_dir = Path("examples/dsl")
    de_files = sorted(examples_dir.glob("*.de"))
    assert len(de_files) >= 6
    for path in de_files:
        spec = compile_dsl_file(path)
        assert len(spec.nodes) >= 1
        assert lint_dsl_file(path, known_tools=known) == []

    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'dsl_cli.db'}")
    init_db(db_engine)
    app = create_app(
        db_engine=db_engine,
        predictor=_CascadeStubPredictor(),
        media_store=ContentAddressedMediaStore(tmp_path / "m"),
    )
    client = TestClient(app)
    rc = cli_main(
        [
            "run",
            "examples/dsl/01-ip-security-triage.de",
            "--input",
            "examples/dsl/01-ip-security-triage.input.json",
        ],
        client=client,
    )
    assert rc == 0
    assert cli_main(["diagram", "examples/dsl/01-ip-security-triage.de"], client=client) == 0


def test_tool_registry_and_cpu_tool_worker(tmp_path: Path) -> None:
    from decision_engine.tool_worker import process_one_tool_job

    db_engine = create_db_engine(f"sqlite:///{tmp_path / 'tools.db'}")
    init_db(db_engine)
    app = create_app(
        db_engine=db_engine,
        predictor=_CascadeStubPredictor(),
        media_store=ContentAddressedMediaStore(tmp_path / "m"),
    )
    client = TestClient(app)

    # Register a persistent tool mapping pointing to built-in ip_reputation
    reg = client.post(
        "/tools/definitions",
        json={
            "name": "soc_ip_check",
            "kind": "python",
            "target": "ip_reputation",
            "params_schema": {"ip": "string"},
        },
    )
    assert reg.status_code == 201
    assert "soc_ip_check" in client.get("/tools").json()

    # Sync test endpoint
    tested = client.post("/tools/soc_ip_check/test", json={"params": {"ip": "185.220.101.4"}})
    assert tested.status_code == 200
    assert tested.json()["tor_exit"] is True

    # Async CPU tool_worker job
    submitted = client.post("/tools/soc_ip_check/jobs", json={"params": {"ip": "185.220.101.4"}})
    assert submitted.status_code == 202
    job_id = submitted.json()["job_id"]
    assert process_one_tool_job(db_engine, app.state.tool_registry, worker_id="cpu-w1") is True
    assert process_one_tool_job(db_engine, app.state.tool_registry, worker_id="cpu-w1") is False

    done = client.get(f"/tool-jobs/{job_id}").json()
    assert done["status"] == "succeeded"
    assert done["result_payload"]["tor_exit"] is True
