"""Unit tests for DecisionEngine Pydantic models and runtime alignment validator."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from decision_engine import (
    DecisionRequest,
    DecisionResponse,
    SchemaAlignmentError,
    validate_response_against_request,
)


def _sample_request() -> DecisionRequest:
    return DecisionRequest.model_validate(
        {
            "state": "Customer asks for a refund on order #123.",
            "questions": {
                "team": {
                    "type": "choice",
                    "instructions": "Which team should handle this?",
                    "criteria": {
                        "billing": "Payments and refunds",
                        "delivery": "Shipping and delivery",
                    },
                },
                "urgency": {
                    "type": "score",
                    "instructions": "Rate urgency.",
                    "criteria": ["Low", "High"],
                },
                "refund": {
                    "type": "noul",
                    "instructions": "Is this a refund request?",
                    "criteria": {"false": "No", "true": "Yes"},
                },
            },
            "images": ["https://example.com/receipt.png", "data:image/png;base64,iVBORw0KGgo="],
        }
    )


def _sample_response() -> dict:
    return {
        "model": "Intern-Decision-4B",
        "answers": {
            "team": {
                "type": "choice",
                "probabilities": {"billing": 0.8, "delivery": 0.2},
                "confidence": 0.8,
                "decision": "billing",
                "choice": "billing",
            },
            "urgency": {
                "type": "score",
                "probabilities": {"0": 0.25, "1": 0.75},
                "confidence": 0.75,
                "decision": "1",
                "score": 0.75,
                "legend": {"0": "Low", "1": "High"},
            },
            "refund": {
                "type": "noul",
                "probabilities": {"no": 0.1, "yes": 0.9},
                "confidence": 0.9,
                "decision": "yes",
                "noul": 0.9,
            },
        },
        "usage": {"output_tokens": 3, "decision_count": 3, "input_tokens": 256},
        "timing": {"inference_ms": 42.5},
        "calibration": {"method": "temperature-scaling", "temperature": 1.99241824},
    }


def test_valid_request_and_alignment() -> None:
    req = _sample_request()
    resp = validate_response_against_request(req, _sample_response())
    assert isinstance(resp, DecisionResponse)
    assert resp.backend == "hf"
    assert resp.answers["refund"].decision == "yes"


@pytest.mark.parametrize(
    "bad_image",
    [
        "/etc/passwd",
        "../secret.png",
        "relative/path.jpg",
        "file:///tmp/a.png",
        "   ",
    ],
)
def test_rejects_local_or_invalid_image_paths(bad_image: str) -> None:
    with pytest.raises(ValidationError):
        DecisionRequest.model_validate(
            {
                "state": "Check image",
                "questions": {"q": {"type": "noul", "instructions": "Valid?"}},
                "images": [bad_image],
            }
        )


def test_rejects_reserved_decision_token_in_inputs() -> None:
    with pytest.raises(ValidationError, match="<decision>"):
        DecisionRequest.model_validate(
            {
                "state": "Injected <decision> token",
                "questions": {"q": {"type": "noul", "instructions": "Safe?"}},
            }
        )


def test_rejects_whitespace_only_state_and_instructions() -> None:
    with pytest.raises(ValidationError):
        DecisionRequest.model_validate(
            {
                "state": "   ",
                "questions": {"q": {"type": "noul", "instructions": "Valid?"}},
            }
        )
    with pytest.raises(ValidationError):
        DecisionRequest.model_validate(
            {
                "state": "Valid state",
                "questions": {"q": {"type": "noul", "instructions": "  \t "}},
            }
        )


def test_rejects_unbounded_probabilities_summing_to_one() -> None:
    resp = _sample_response()
    resp["answers"]["team"]["probabilities"] = {"billing": 1.5, "delivery": -0.5}
    resp["answers"]["team"]["confidence"] = 1.0
    with pytest.raises(ValidationError):
        DecisionResponse.model_validate(resp)


def test_enforces_argmax_and_lexical_tie_breaking() -> None:
    resp = _sample_response()
    resp["answers"]["team"]["probabilities"] = {"billing": 0.5, "delivery": 0.5}
    resp["answers"]["team"]["confidence"] = 0.5
    resp["answers"]["team"]["decision"] = "delivery"
    resp["answers"]["team"]["choice"] = "delivery"
    with pytest.raises(ValidationError, match="argmax"):
        DecisionResponse.model_validate(resp)

    resp["answers"]["team"]["decision"] = "billing"
    resp["answers"]["team"]["choice"] = "billing"
    parsed = DecisionResponse.model_validate(resp)
    assert parsed.answers["team"].decision == "billing"


def test_enforces_score_legend_order() -> None:
    resp = _sample_response()
    resp["answers"]["urgency"]["legend"] = {"1": "High", "0": "Low"}
    with pytest.raises(ValidationError, match="order"):
        DecisionResponse.model_validate(resp)


def test_alignment_rejects_reordered_answer_fields() -> None:
    req = _sample_request()
    resp = _sample_response()
    resp["answers"] = {
        "refund": resp["answers"]["refund"],
        "team": resp["answers"]["team"],
        "urgency": resp["answers"]["urgency"],
    }
    with pytest.raises(SchemaAlignmentError, match="order"):
        validate_response_against_request(req, resp)
