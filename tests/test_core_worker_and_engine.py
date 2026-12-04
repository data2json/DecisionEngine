"""Core unit tests for worker.py, engine.py, and continuous.py."""

from __future__ import annotations

from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, select

from decision_engine.db.models import DecisionAuditLog, DecisionJob, JobStatus
from decision_engine.db.queue import enqueue_job
from decision_engine.worker import process_batch_jobs, process_one_job


class _FakePredictor:
    def predict(self, request: Any) -> dict[str, Any]:
        req = request if isinstance(request, dict) else request.model_dump()
        if req.get("state") == "BOOM":
            raise RuntimeError("boom!")
        return {
            "model": "fake-fp8",
            "answers": {"ok": {"type": "noul", "decision": "yes", "probabilities": {"yes": 0.9, "no": 0.1}}},
            "timing": {"total_ms": 1.2},
            "calibration": {"temperature": 1.55},
        }


class _FakeBatchEngine:
    def submit(self, payload: dict[str, Any]) -> Future[dict[str, Any]]:
        fut: Future[dict[str, Any]] = Future()
        if payload.get("state") == "BOOM":
            fut.set_exception(RuntimeError("batch boom"))
        else:
            fut.set_result(
                {
                    "model": "fake-batch",
                    "answers": {"ok": {"type": "noul", "decision": "yes", "probabilities": {"yes": 0.95, "no": 0.05}}},
                    "timing": {"total_ms": 2.0},
                    "calibration": {"temperature": 1.55},
                }
            )
        return fut


def _make_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    return engine


def test_worker_process_one_job_and_batch_jobs() -> None:
    engine = _make_engine()
    pred = _FakePredictor()

    # Empty queue -> False / 0
    assert process_one_job(engine, pred, "w1") is False
    assert process_batch_jobs(engine, _FakeBatchEngine(), "w1") == 0

    # Enqueue 1 good + 1 failing job for process_one_job
    with Session(engine) as session:
        j1 = enqueue_job(session, {"state": "hello", "questions": {"ok": {"type": "noul", "instructions": "ok?"}}})
        j2 = enqueue_job(session, {"state": "BOOM", "questions": {"ok": {"type": "noul", "instructions": "ok?"}}})
        id1, id2 = j1.id, j2.id

    assert process_one_job(engine, pred, "w1") is True
    assert process_one_job(engine, pred, "w1") is True

    with Session(engine) as session:
        assert session.get(DecisionJob, id1).status == JobStatus.SUCCEEDED.value  # type: ignore[union-attr]
        assert session.get(DecisionJob, id2).status == JobStatus.FAILED.value  # type: ignore[union-attr]

    # Enqueue 2 good + 1 failing job for process_batch_jobs
    with Session(engine) as session:
        b1 = enqueue_job(session, {"state": "a", "questions": {"ok": {"type": "noul", "instructions": "ok?"}}})
        b2 = enqueue_job(session, {"state": "b", "questions": {"ok": {"type": "noul", "instructions": "ok?"}}})
        b3 = enqueue_job(session, {"state": "BOOM", "questions": {"ok": {"type": "noul", "instructions": "ok?"}}})
        bid1, bid2, bid3 = b1.id, b2.id, b3.id

    n = process_batch_jobs(engine, _FakeBatchEngine(), "w-batch", max_batch_size=8)
    assert n == 3

    with Session(engine) as session:
        assert session.get(DecisionJob, bid1).status == JobStatus.SUCCEEDED.value  # type: ignore[union-attr]
        assert session.get(DecisionJob, bid2).status == JobStatus.SUCCEEDED.value  # type: ignore[union-attr]
        assert session.get(DecisionJob, bid3).status == JobStatus.FAILED.value  # type: ignore[union-attr]
        audits = list(session.exec(select(DecisionAuditLog)).all())
        assert len(audits) >= 3


def test_hf_engine_and_continuous_batch_engine_with_fake_torch() -> None:
    torch = pytest.importorskip("torch")

    from decision_engine.continuous import ContinuousBatchEngine
    from decision_engine.engine import HFDecisionEngine

    MARKER_ID = 99
    YES_ID = 10
    NO_ID = 11
    VOCAB = 128
    HIDDEN = 16

    class _FakeTokenizer:
        pad_token_id = 0
        eos_token_id = 1

        def apply_chat_template(self, messages: Any, **kwargs: Any) -> str:
            return "prompt <decision> end"

        def __call__(self, text: str, return_tensors: str = "pt", add_special_tokens: bool = False) -> Any:
            class _BatchDict(dict):
                def to(self, device: Any) -> Any:
                    return self

            # Place MARKER_ID at position 2
            ids = torch.tensor([[5, 6, MARKER_ID, 7]], dtype=torch.long)
            return _BatchDict({"input_ids": ids, "attention_mask": torch.ones_like(ids)})

        def encode(self, token: str, add_special_tokens: bool = False) -> list[int]:
            t = token.strip().lower()
            if t in {"yes", "a", "1", "true"}:
                return [YES_ID]
            if t in {"no", "b", "0", "false"}:
                return [NO_ID]
            return [20]

    class _FakeInnerModel(torch.nn.Module):
        def forward(self, input_ids: Any, attention_mask: Any = None, **kwargs: Any) -> Any:
            bsz, seq = input_ids.shape
            h = torch.zeros((bsz, seq, HIDDEN), dtype=torch.float32)
            h[:, :, 0] = 2.0  # drives YES_ID logit higher
            return SimpleNamespace(last_hidden_state=h)

    class _FakeLmHead(torch.nn.Module):
        def forward(self, hidden: Any) -> Any:
            shape = (*hidden.shape[:-1], VOCAB)
            logits = torch.zeros(shape, dtype=torch.float32)
            logits[..., YES_ID] = 3.0
            logits[..., NO_ID] = 0.5
            return logits

    class _FakeModel(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.model = _FakeInnerModel()
            self.lm_head = _FakeLmHead()

        def forward(self, input_ids: Any, attention_mask: Any = None, **kwargs: Any) -> Any:
            h = self.model(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
            return SimpleNamespace(logits=self.lm_head(h))

    # Construct HFDecisionEngine without loading weights from disk
    eng = object.__new__(HFDecisionEngine)
    eng.checkpoint = "fake-ckpt"
    eng.model_name = "fake-4b"
    eng.max_length = 256
    eng.device = torch.device("cpu")
    eng.temperature = 1.5
    eng.calibration_source = None
    eng.tokenizer = _FakeTokenizer()
    eng.marker_id = MARKER_ID
    eng.model = _FakeModel().eval()

    # 1. Direct HFDecisionEngine.predict()
    req = {
        "state": "Order #123 arrived damaged.",
        "questions": {"refund": {"type": "noul", "instructions": "Approve refund?"}},
    }
    out = eng.predict(req)
    assert out["answers"]["refund"]["decision"] in {"yes", "no"}
    assert sum(out["answers"]["refund"]["probabilities"].values()) == pytest.approx(1.0)

    # 2. ContinuousBatchEngine concurrent submit + batch execution + stop
    cbe = ContinuousBatchEngine(eng, max_batch_size=4, max_wait_ms=5.0)
    try:
        f1 = cbe.submit(req)
        f2 = cbe.submit(req)
        r1 = f1.result(timeout=5.0)
        r2 = f2.result(timeout=5.0)
        assert r1["answers"]["refund"]["decision"] == out["answers"]["refund"]["decision"]
        assert r2["answers"]["refund"]["decision"] == out["answers"]["refund"]["decision"]
    finally:
        cbe.close()
