"""Tests for all 5 new .de DSL & GraphRunner primitives: review, stop, or/else, foreach, retry/on_error."""

from __future__ import annotations

from typing import Any

from decision_engine.dsl import compile_dsl
from decision_engine.graph import GraphRunner, ToolRegistry


class _StubPred:
    def __init__(self, decision: str = "yes", prob: float = 0.9) -> None:
        self.decision = decision
        self.prob = prob

    def predict(self, request: Any) -> dict[str, Any]:
        req = request if isinstance(request, dict) else request.model_dump()
        ans = {}
        for k in req["questions"]:
            ans[k] = {
                "type": "noul",
                "decision": self.decision,
                "probabilities": {"yes": self.prob, "no": 1.0 - self.prob},
            }
        return {"model": "stub", "answers": ans, "timing": {"total_ms": 1.0}}


def test_dsl_review_stop_or_and_else_branching() -> None:
    dsl = """
pipeline triage_with_review:
  decide check:
    binary is_risky "Is this risky?"
  review escalate "Borderline risk" queue soc when decisions.check.is_risky.decision == "yes" or decisions.check.is_risky.probabilities.yes >= 0.8
  stop allow_clean "Benign traffic" else
"""
    spec = compile_dsl(dsl)

    # Case 1: risky -> takes `review` branch (OR condition matched)
    trace_risky = GraphRunner(_StubPred("yes", 0.9), ToolRegistry()).run(spec, state="bad")
    assert len(trace_risky.reviews) == 1
    assert trace_risky.reviews[0]["queue"] == "soc"
    assert trace_risky.stopped_reason is None

    # Case 2: benign -> takes `else` branch (`stop allow_clean`)
    trace_clean = GraphRunner(_StubPred("no", 0.1), ToolRegistry()).run(spec, state="good")
    assert len(trace_clean.reviews) == 0
    assert trace_clean.stopped_reason == "Benign traffic"


def test_dsl_tool_foreach_retry_and_on_error_continue() -> None:
    calls: list[str] = []

    def flaky_lookup(ip: str) -> dict[str, Any]:
        calls.append(ip)
        if ip == "bad.ip":
            raise RuntimeError("upstream timeout")
        return {"ip": ip, "ok": True}

    reg = ToolRegistry()
    reg.register("lookup", flaky_lookup)

    dsl = """
pipeline batch_ip_scan:
  tool scan using "lookup" foreach state.ips retry 1 on_error continue:
    ip = item
"""
    spec = compile_dsl(dsl)
    trace = GraphRunner(_StubPred(), reg).run(spec, state={"ips": ["1.1.1.1", "bad.ip", "8.8.8.8"]})
    out = trace.tool_outputs["scan"]
    assert len(out) == 3
    assert out[0] == {"ip": "1.1.1.1", "ok": True}
    assert out[1]["skipped"] is True and "upstream timeout" in out[1]["error"]
    assert out[2] == {"ip": "8.8.8.8", "ok": True}
    # bad.ip was retried once (2 total attempts)
    assert calls.count("bad.ip") == 2


def test_validate_dsl_catches_semantic_errors_and_cli_validate(tmp_path) -> None:
    from decision_engine.cli import main as cli_main
    from decision_engine.dsl import validate_dsl

    good_dsl = """
pipeline valid_flow:
  extract ip as ipv4
  decide check:
    binary is_bad "Bad?"
  tool intel using "ip_reputation" when decisions.check.is_bad.decision == "yes":
    ip = extracted.ip
  stop clean "ok" else
"""
    assert validate_dsl(good_dsl, known_tools={"ip_reputation"}) == []

    bad_dsl = """
pipeline broken_flow:
  decide check:
    binary is_bad "Bad?"
  tool intel using "missing_tool" when decisions.check.no_such_field.decision == "yes":
    ip = extracted.ip
"""
    errs = validate_dsl(bad_dsl, known_tools={"ip_reputation"})
    assert any("unregistered tool" in e for e in errs)
    assert any("no field 'no_such_field'" in e for e in errs)
    assert any("extracted.ip" in e for e in errs)

    f_ok = tmp_path / "ok.de"
    f_ok.write_text(good_dsl, encoding="utf-8")
    assert cli_main(["validate", str(f_ok), "--check-tools"]) == 0

    f_bad = tmp_path / "bad.de"
    f_bad.write_text(bad_dsl, encoding="utf-8")
    assert cli_main(["validate", str(f_bad), "--check-tools"]) == 1
