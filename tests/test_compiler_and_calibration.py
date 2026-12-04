"""Tests for Intern-Decision prompt compiler and temperature calibration."""

from __future__ import annotations

import json
import math

import pytest

from decision_engine.calibration import DEFAULT_TEMPERATURE, calibrate_logits
from decision_engine.compiler import SYSTEM_PROMPT, compile_request
from decision_engine.models import DECISION_TOKEN, DecisionRequest


def test_compile_request_matches_intern_decision_format() -> None:
    req = DecisionRequest.model_validate(
        {
            "state": "Order delayed by 5 days.",
            "questions": {
                "route": {
                    "type": "choice",
                    "instructions": "Pick team.",
                    "criteria": {"billing": "Refunds", "shipping": "Logistics"},
                },
                "escalate": {
                    "type": "noul",
                    "instructions": "Escalate?",
                },
            },
        }
    )
    compiled = compile_request(req, num_images=1)
    assert compiled.fields == ("route", "escalate")
    assert compiled.symbols["route"] == ("A", "B")
    assert compiled.symbols["escalate"] == ("A", "B")
    assert compiled.messages[0] == {"role": "system", "content": SYSTEM_PROMPT}

    user_content = compiled.messages[1]["content"]
    assert isinstance(user_content, list)
    assert user_content[0] == {"type": "image"}
    assert "A = billing: Refunds" in user_content[1]["text"]
    assert "A = no: The answer is no" in user_content[1]["text"]

    skeleton = json.loads(compiled.messages[2]["content"])
    assert skeleton == {"route": DECISION_TOKEN, "escalate": DECISION_TOKEN}


def test_calibrate_logits_preserves_argmax_and_softens_distribution() -> None:
    raw = calibrate_logits([3.0, 1.0], ["a", "b"], temperature=1.0)
    cal = calibrate_logits([3.0, 1.0], ["a", "b"], temperature=DEFAULT_TEMPERATURE)
    assert math.isclose(sum(cal.values()), 1.0, rel_tol=1e-6)
    assert cal["a"] > cal["b"]
    assert cal["a"] < raw["a"]


def test_calibrate_logits_rejects_non_positive_temperature() -> None:
    with pytest.raises(ValueError):
        calibrate_logits([1.0, 0.0], ["a", "b"], temperature=0.0)
