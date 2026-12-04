# DecisionEngine — Data Models & Validation Architecture

This document specifies the strict Pydantic v2 models and runtime cross-model alignment validator for the `DecisionEngine` ABI.

---

## 1. Validation Policy

| Layer | Extra Fields | Strict Mode | Rationale |
| :--- | :--- | :--- | :--- |
| Request models (`DecisionRequest`, `QuestionSpec`) | `extra="forbid"` | `strict=True` | Catch typos and invalid types before tokenization/GPU execution. |
| Answer payloads (`ChoiceAnswer`, `ScoreAnswer`, `NoulAnswer`) | `extra="forbid"` | `strict=True` | Guarantee exact typed contract for downstream consumers. |
| Response envelope (`DecisionResponse`, `UsageStats`) | `extra="allow"` | `strict=True` | Maintain compatibility with Jev extensions (`prompt_tokens`, `total_tokens`, custom metrics). |

---

## 2. Reference Pydantic v2 Schemas

```python
from __future__ import annotations

import math
from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Exception Hierarchy
# ---------------------------------------------------------------------------

class DecisionEngineError(Exception):
    """Base exception for all DecisionEngine errors."""


class RequestValidationError(DecisionEngineError, ValueError):
    """Raised when an incoming request violates schema or reserved-token constraints."""


class ContextLengthError(DecisionEngineError, ValueError):
    """Raised when rendered input tokens exceed max_length (truncation is forbidden)."""


class MediaError(DecisionEngineError, ValueError):
    """Raised when an image URI/payload is invalid, disallowed, or fails to fetch/decode."""


class ModelArtifactError(DecisionEngineError, RuntimeError):
    """Raised when checkpoint, tokenizer, or calibration artifacts are invalid or mismatched."""


class SchemaAlignmentError(DecisionEngineError, ValueError):
    """Raised when a DecisionResponse diverges from its originating DecisionRequest."""


DECISION_TOKEN = "<decision>"


def _require_non_blank(value: str, field_name: str) -> str:
    if not value.strip():
        raise ValueError(f"{field_name} must be a non-empty, non-whitespace string")
    return value


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# ---------------------------------------------------------------------------
# Request Question Variants
# ---------------------------------------------------------------------------

class ChoiceQuestion(StrictBaseModel):
    type: Literal["choice"]
    instructions: str = Field(..., min_length=1)
    criteria: dict[str, str] = Field(
        ...,
        min_length=2,
        max_length=62,
        description="Ordered mapping of option value -> description.",
    )

    @field_validator("instructions")
    @classmethod
    def validate_instructions(cls, v: str) -> str:
        return _require_non_blank(v, "instructions")

    @field_validator("criteria")
    @classmethod
    def validate_non_empty_keys(cls, v: dict[str, str]) -> dict[str, str]:
        if any(not k.strip() for k in v):
            raise ValueError("choice criteria keys must be non-empty strings")
        return v


class ScoreQuestion(StrictBaseModel):
    type: Literal["score"]
    instructions: str = Field(..., min_length=1)
    criteria: list[str] | dict[str, str] = Field(
        ...,
        description="List of labels (indexed '0', '1', ...) or ordered dict with finite numeric string keys.",
    )

    @field_validator("instructions")
    @classmethod
    def validate_instructions(cls, v: str) -> str:
        return _require_non_blank(v, "instructions")

    @field_validator("criteria")
    @classmethod
    def validate_score_criteria(cls, v: list[str] | dict[str, str]) -> list[str] | dict[str, str]:
        if not (2 <= len(v) <= 62):
            raise ValueError("score criteria must contain between 2 and 62 options")

        if isinstance(v, dict):
            for key in v:
                if key != key.strip() or "_" in key:
                    raise ValueError(f"score criteria key {key!r} must be a canonical numeric string")
                try:
                    num = float(key)
                except ValueError as exc:
                    raise ValueError(f"score criteria key {key!r} is not numeric") from exc
                if not math.isfinite(num):
                    raise ValueError(f"score criteria key {key!r} must be finite")
        return v


class NoulQuestion(StrictBaseModel):
    type: Literal["noul"]
    instructions: str = Field(..., min_length=1)
    criteria: dict[str, str] | None = Field(
        default=None,
        description="Optional descriptions keyed by {'no', 'yes'} or {'false', 'true'}.",
    )

    @field_validator("instructions")
    @classmethod
    def validate_instructions(cls, v: str) -> str:
        return _require_non_blank(v, "instructions")

    @field_validator("criteria")
    @classmethod
    def validate_noul_criteria(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is None:
            return v
        keys = set(v.keys())
        if keys not in ({"no", "yes"}, {"false", "true"}):
            raise ValueError("noul criteria keys must be exact sets {'no', 'yes'} or {'false', 'true'}")
        return v


QuestionSpec = Annotated[
    Union[ChoiceQuestion, ScoreQuestion, NoulQuestion],
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Request Envelope
# ---------------------------------------------------------------------------

class DecisionRequest(StrictBaseModel):
    state: str = Field(..., min_length=1)
    questions: dict[str, QuestionSpec] = Field(..., min_length=1, max_length=16)
    images: list[str] | None = Field(
        default=None,
        max_length=8,
        description="Up to 8 remote HTTP(S) image URIs or base64 data URIs (no local paths).",
    )
    model: str | None = Field(default=None)

    @field_validator("state")
    @classmethod
    def validate_state(cls, v: str) -> str:
        return _require_non_blank(v, "state")

    @field_validator("questions")
    @classmethod
    def validate_question_names(cls, v: dict[str, QuestionSpec]) -> dict[str, QuestionSpec]:
        if any(not name.strip() for name in v):
            raise ValueError("question field names must be non-empty strings")
        return v

    @field_validator("images")
    @classmethod
    def validate_images(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        for idx, item in enumerate(v):
            if not item.strip():
                raise ValueError(f"images[{idx}] must be a non-empty URI or base64 data URI")
            if not item.startswith(("http://", "https://", "data:image/")):
                raise ValueError(
                    f"images[{idx}] must be an http(s):// URL or data:image/ URI; local paths are forbidden"
                )
        return v

    @model_validator(mode="after")
    def validate_no_reserved_decision_token(self) -> DecisionRequest:
        if DECISION_TOKEN in self.state:
            raise ValueError(f"Reserved token {DECISION_TOKEN!r} is forbidden in state")
        for name, q in self.questions.items():
            if DECISION_TOKEN in name or DECISION_TOKEN in q.instructions:
                raise ValueError(f"Reserved token {DECISION_TOKEN!r} is forbidden in question {name!r}")
            if isinstance(q.criteria, dict):
                for k, desc in q.criteria.items():
                    if DECISION_TOKEN in k or DECISION_TOKEN in desc:
                        raise ValueError(f"Reserved token {DECISION_TOKEN!r} is forbidden in criteria of {name!r}")
            elif isinstance(q.criteria, list):
                if any(DECISION_TOKEN in label for label in q.criteria):
                    raise ValueError(f"Reserved token {DECISION_TOKEN!r} is forbidden in criteria of {name!r}")
        return self


# ---------------------------------------------------------------------------
# Response Answer Variants
# ---------------------------------------------------------------------------

def _argmax_lexical(probs: dict[str, float]) -> str:
    return min(probs, key=lambda label: (-probs[label], label))


class BaseAnswer(StrictBaseModel):
    probabilities: dict[str, float]
    confidence: float = Field(..., ge=0.0, le=1.0)
    decision: str
    source: Literal["local"] = "local"

    @model_validator(mode="after")
    def validate_distribution(self) -> BaseAnswer:
        if not self.probabilities:
            raise ValueError("probabilities cannot be empty")
        for opt, p in self.probabilities.items():
            if not math.isfinite(p) or not (0.0 <= p <= 1.0):
                raise ValueError(f"probability for {opt!r} must be finite and in [0.0, 1.0] (got {p})")
        if self.decision not in self.probabilities:
            raise ValueError(f"decision {self.decision!r} missing from probabilities keys")
        total = sum(self.probabilities.values())
        if not math.isclose(total, 1.0, rel_tol=1e-4, abs_tol=1e-4):
            raise ValueError(f"probabilities must sum to 1.0 (got {total})")
        expected_decision = _argmax_lexical(self.probabilities)
        if self.decision != expected_decision:
            raise ValueError(
                f"decision {self.decision!r} does not match argmax {expected_decision!r}"
            )
        expected_conf = self.probabilities[expected_decision]
        if not math.isclose(self.confidence, expected_conf, rel_tol=1e-5, abs_tol=1e-5):
            raise ValueError(
                f"confidence ({self.confidence}) must equal max probability ({expected_conf})"
            )
        return self


class ChoiceAnswer(BaseAnswer):
    type: Literal["choice"]
    choice: str

    @model_validator(mode="after")
    def validate_choice_matches_decision(self) -> ChoiceAnswer:
        if self.choice != self.decision:
            raise ValueError("choice field must match decision")
        return self


class ScoreAnswer(BaseAnswer):
    type: Literal["score"]
    score: float
    legend: dict[str, str]

    @model_validator(mode="after")
    def validate_score_keys(self) -> ScoreAnswer:
        if list(self.legend.keys()) != list(self.probabilities.keys()):
            raise ValueError("legend keys must match probabilities keys in order")
        if not math.isfinite(self.score):
            raise ValueError("expected score must be finite")
        return self


class NoulAnswer(BaseAnswer):
    type: Literal["noul"]
    noul: float = Field(..., ge=0.0, le=1.0)
    decision: Literal["no", "yes"]

    @model_validator(mode="after")
    def validate_noul_keys(self) -> NoulAnswer:
        if set(self.probabilities.keys()) != {"no", "yes"}:
            raise ValueError("noul probabilities must contain exact keys {'no', 'yes'}")
        if not math.isclose(self.noul, self.probabilities["yes"], rel_tol=1e-5, abs_tol=1e-5):
            raise ValueError("noul field must equal probabilities['yes']")
        return self


AnswerSpec = Annotated[
    Union[ChoiceAnswer, ScoreAnswer, NoulAnswer],
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Response Envelope
# ---------------------------------------------------------------------------

class UsageStats(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    output_tokens: int = Field(..., ge=1)
    decision_count: int = Field(..., ge=1)


class DecisionResponse(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    model: str = Field(..., min_length=1)
    answers: dict[str, AnswerSpec]
    usage: UsageStats
    backend: Literal["hf"] = "hf"
    timing: dict[str, float] | None = None
    calibration: dict[str, float | str | bool] | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str) -> str:
        return _require_non_blank(v, "model")

    @field_validator("timing")
    @classmethod
    def validate_timing(cls, v: dict[str, float] | None) -> dict[str, float] | None:
        if v is None:
            return v
        for k, val in v.items():
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"timing[{k!r}] must be finite and non-negative (got {val})")
        return v
```

---

## 3. Cross-Model Alignment Validator

Schema validation alone cannot verify that a `DecisionResponse` corresponds to its originating `DecisionRequest`. The alignment validator enforces five runtime guarantees:

1. **Field Name & Order Parity**: `response.answers` has the exact same keys in the exact same insertion order as `request.questions`.
2. **Type Parity**: Every answer's `type` matches its originating question's `type`.
3. **Option & Legend Parity**:
   - `choice`: `probabilities` keys match `criteria` keys in order.
   - `score`: `list[str]` criteria is normalized to `{"0": ..., "1": ...}`; both `probabilities` keys and `legend` must match exactly.
   - `noul`: `probabilities` keys must be `["no", "yes"]` in that exact order.
4. **Expected-Value Integrity**: For `score` answers, `ans.score` must match $\sum_k \text{float}(k) \cdot p_k$ within `1e-4`.
5. **Usage Accounting**: `usage.decision_count` and `usage.output_tokens` both equal `len(request.questions)`.

```python
import math
from typing import Any


class SchemaAlignmentError(ValueError):
    """Raised when a DecisionResponse diverges from its originating DecisionRequest."""


def validate_response_against_request(
    request: DecisionRequest,
    response: DecisionResponse | dict[str, Any],
) -> DecisionResponse:
    parsed = (
        response
        if isinstance(response, DecisionResponse)
        else DecisionResponse.model_validate(response)
    )

    req_keys = list(request.questions.keys())
    ans_keys = list(parsed.answers.keys())

    if set(req_keys) != set(ans_keys):
        missing = sorted(set(req_keys) - set(ans_keys))
        extra = sorted(set(ans_keys) - set(req_keys))
        raise SchemaAlignmentError(
            f"Answer keys mismatch: missing={missing}, extra={extra}"
        )

    if req_keys != ans_keys:
        raise SchemaAlignmentError(
            f"Answer field order {ans_keys} does not match request order {req_keys}"
        )

    expected_count = len(req_keys)
    if parsed.usage.decision_count != expected_count:
        raise SchemaAlignmentError(
            f"usage.decision_count ({parsed.usage.decision_count}) != question count ({expected_count})"
        )
    if parsed.usage.output_tokens != expected_count:
        raise SchemaAlignmentError(
            f"usage.output_tokens ({parsed.usage.output_tokens}) != question count ({expected_count})"
        )

    for field_name, q_spec in request.questions.items():
        ans = parsed.answers[field_name]

        if ans.type != q_spec.type:
            raise SchemaAlignmentError(
                f"[{field_name}] Type mismatch: request={q_spec.type!r}, response={ans.type!r}"
            )

        if isinstance(q_spec, ChoiceQuestion):
            assert isinstance(ans, ChoiceAnswer)
            expected_opts = list(q_spec.criteria.keys())
            actual_opts = list(ans.probabilities.keys())
            if actual_opts != expected_opts:
                raise SchemaAlignmentError(
                    f"[{field_name}] Choice option mismatch: expected={expected_opts}, got={actual_opts}"
                )

        elif isinstance(q_spec, ScoreQuestion):
            assert isinstance(ans, ScoreAnswer)
            expected_legend = (
                {str(i): label for i, label in enumerate(q_spec.criteria)}
                if isinstance(q_spec.criteria, list)
                else dict(q_spec.criteria)
            )
            if list(ans.probabilities.keys()) != list(expected_legend.keys()):
                raise SchemaAlignmentError(
                    f"[{field_name}] Score bucket keys mismatch: expected={list(expected_legend.keys())}, got={list(ans.probabilities.keys())}"
                )
            if list(ans.legend.keys()) != list(expected_legend.keys()) or ans.legend != expected_legend:
                raise SchemaAlignmentError(
                    f"[{field_name}] Score legend mismatch: expected={expected_legend}, got={ans.legend}"
                )

            expected_ev = sum(
                float(k) * p for k, p in ans.probabilities.items()
            )
            if not math.isclose(ans.score, expected_ev, rel_tol=1e-4, abs_tol=1e-4):
                raise SchemaAlignmentError(
                    f"[{field_name}] Expected score {ans.score} diverges from sum(v*p)={expected_ev}"
                )

        elif isinstance(q_spec, NoulQuestion):
            assert isinstance(ans, NoulAnswer)
            if list(ans.probabilities.keys()) != ["no", "yes"]:
                raise SchemaAlignmentError(
                    f"[{field_name}] Noul option order must be ['no', 'yes'], got={list(ans.probabilities.keys())}"
                )

    return parsed
```
