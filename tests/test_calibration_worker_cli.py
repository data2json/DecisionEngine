"""Coverage tests for calibration.py, tool_worker.py, and cli.py."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel

from decision_engine.api import create_app
from decision_engine.calibration import load_calibration
from decision_engine.cli import main as cli_main
from decision_engine.db.models import JobStatus, ToolDefinition, ToolJob, ToolKind
from decision_engine.errors import DecisionEngineError, ModelArtifactError
from decision_engine.graph import ToolRegistry
from decision_engine.tool_worker import (
    _resolve_headers,
    execute_tool_definition,
    process_one_tool_job,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_load_calibration_happy_and_error_paths(tmp_path: Path) -> None:
    ckpt = tmp_path / "ckpt"
    ckpt.mkdir()
    files = {
        "config.json": b'{"architectures": ["Qwen3"]}',
        "tokenizer.json": b'{"version": "1.0"}',
        "model.safetensors": b"fake-weights-bytes",
    }
    hashes = {}
    for fname, content in files.items():
        (ckpt / fname).write_bytes(content)
        hashes[fname] = _sha256_bytes(content)

    cal_file = tmp_path / "cal.json"
    cal_file.write_text(
        json.dumps(
            {
                "method": "temperature-scaling",
                "fit_split": "calibration",
                "temperature": 1.55,
                "checkpoint_hashes": hashes,
            }
        ),
        encoding="utf-8",
    )
    assert load_calibration(cal_file, ckpt) == pytest.approx(1.55)

    # Hash mismatch
    (ckpt / "model.safetensors").write_bytes(b"tampered")
    with pytest.raises(ModelArtifactError, match="hash mismatch"):
        load_calibration(cal_file, ckpt)
    (ckpt / "model.safetensors").write_bytes(files["model.safetensors"])

    # Unsupported method
    bad_method = tmp_path / "bad_method.json"
    bad_method.write_text(json.dumps({"method": "platt", "fit_split": "calibration"}), encoding="utf-8")
    with pytest.raises(ModelArtifactError, match="Unsupported"):
        load_calibration(bad_method, ckpt)

    # Missing required hashes
    missing_h = tmp_path / "missing_h.json"
    missing_h.write_text(
        json.dumps({"method": "temperature-scaling", "fit_split": "calibration", "checkpoint_hashes": {"config.json": "abc"}}),
        encoding="utf-8",
    )
    with pytest.raises(ModelArtifactError, match="missing required"):
        load_calibration(missing_h, ckpt)

    # Invalid filename traversal
    trav = tmp_path / "trav.json"
    trav.write_text(
        json.dumps(
            {
                "method": "temperature-scaling",
                "fit_split": "calibration",
                "temperature": 1.0,
                "checkpoint_hashes": {**hashes, "../evil": "abc"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ModelArtifactError, match="Invalid checkpoint hash filename"):
        load_calibration(trav, ckpt)

    # Non-existent checkpoint
    with pytest.raises(ModelArtifactError):
        load_calibration(cal_file, tmp_path / "missing_ckpt")


def test_tool_worker_headers_http_and_failure_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_API_SECRET", "s3cr3t")
    hdrs = _resolve_headers({"Authorization": "secret://MY_API_SECRET", "X-Plain": "ok"})
    assert hdrs == {"Authorization": "s3cr3t", "X-Plain": "ok"}

    # Disabled tool
    disabled = ToolDefinition(name="d", kind=ToolKind.PYTHON.value, target="echo", enabled=False)
    with pytest.raises(DecisionEngineError, match="disabled"):
        execute_tool_definition(disabled, {})

    # Missing required param
    req_def = ToolDefinition(
        name="r",
        kind=ToolKind.PYTHON.value,
        target="echo",
        params_schema={"ip": "string"},
    )
    with pytest.raises(DecisionEngineError, match="missing required param"):
        execute_tool_definition(req_def, {})

    # Missing python registry
    with pytest.raises(DecisionEngineError, match="No Python ToolRegistry"):
        execute_tool_definition(req_def, {"ip": "1.2.3.4"}, python_registry=None)

    # Bad URL scheme
    bad_http = ToolDefinition(name="h", kind=ToolKind.HTTP.value, target="ftp://example.com/{ip}")
    with pytest.raises(DecisionEngineError, match="http\\(s\\)://"):
        execute_tool_definition(bad_http, {"ip": "1.2.3.4"})

    # Unsupported kind
    bad_kind = ToolDefinition(name="k", kind="wasm", target="x")
    with pytest.raises(DecisionEngineError, match="Unsupported tool kind"):
        execute_tool_definition(bad_kind, {})

    # Live local HTTP GET & POST
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"path": self.path}).encode())

        def do_POST(self) -> None:  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"plain-ok")

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return None

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        get_def = ToolDefinition(
            name="hg",
            kind=ToolKind.HTTP.value,
            http_method="GET",
            target=f"http://127.0.0.1:{port}/ip/{{ip}}",
        )
        res_get = execute_tool_definition(get_def, {"ip": "1.2.3.4"})
        assert res_get["ok"] is True
        assert res_get["body"]["path"] == "/ip/1.2.3.4"

        post_def = ToolDefinition(
            name="hp",
            kind=ToolKind.HTTP.value,
            http_method="POST",
            target=f"http://127.0.0.1:{port}/submit",
        )
        res_post = execute_tool_definition(post_def, {"a": 1})
        assert res_post["ok"] is True
        assert res_post["body"] == "plain-ok"
    finally:
        server.shutdown()

    # process_one_tool_job failure path marks job FAILED
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        job = ToolJob(tool_name="nonexistent_tool", params={})
        session.add(job)
        session.commit()
        jid = job.id
    assert process_one_tool_job(engine, ToolRegistry(), "w-1") is True
    with Session(engine) as session:
        updated = session.get(ToolJob, jid)
        assert updated is not None
        assert updated.status == JobStatus.FAILED.value


def test_cli_diagram_and_models(tmp_path: Path) -> None:
    de_file = tmp_path / "sample.de"
    de_file.write_text(
        'pipeline p1:\n  decide d1:\n    binary ok "Is it ok?"\n',
        encoding="utf-8",
    )
    assert cli_main(["diagram", str(de_file)]) == 0

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    app = create_app(db_engine=engine)
    client = TestClient(app)
    assert cli_main(["models", "ls"], client=client) == 0
    assert cli_main(["jobs", "ls"], client=client) == 0
    assert os.path.exists(de_file)
