"""Strict Pydantic v2 data models for the DecisionEngine ABI."""

from __future__ import annotations

import json
import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DECISION_TOKEN = "<decision>"
ANSWER_SYMBOLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def _require_non_blank(value: str, field_name: str) -> str:
    if not value.strip():
        raise ValueError(f"{field_name} must be a non-empty, non-whitespace string")
    return value


def argmax_lexical(probs: dict[str, float]) -> str:
    """Return the option with highest probability, breaking ties lexically."""
    return min(probs, key=lambda label: (-probs[label], label))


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
    def validate_score_criteria(
        cls, v: list[str] | dict[str, str]
    ) -> list[str] | dict[str, str]:
        if not (2 <= len(v) <= 62):
            raise ValueError("score criteria must contain between 2 and 62 options")

        if isinstance(v, dict):
            for key in v:
                if key != key.strip() or "_" in key:
                    raise ValueError(
                        f"score criteria key {key!r} must be a canonical numeric string"
                    )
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
            raise ValueError(
                "noul criteria keys must be exact sets {'no', 'yes'} or {'false', 'true'}"
            )
        return v


QuestionSpec = Annotated[
    ChoiceQuestion | ScoreQuestion | NoulQuestion,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Request Envelope
# ---------------------------------------------------------------------------


class DecisionRequest(StrictBaseModel):
    state: str | dict[str, Any] = Field(...)
    questions: dict[str, QuestionSpec] = Field(..., min_length=1, max_length=16)
    images: list[str] | None = Field(
        default=None,
        max_length=8,
        description="Up to 8 remote HTTP(S) image URIs or base64 data URIs (no local paths).",
    )
    model: str | None = Field(default=None)

    @field_validator("state")
    @classmethod
    def validate_state(cls, v: str | dict[str, Any]) -> str | dict[str, Any]:
        if isinstance(v, str):
            return _require_non_blank(v, "state")
        if not v:
            raise ValueError("state dict must be non-empty")
        return v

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
                    f"images[{idx}] must be an http(s):// URL or data:image/ URI; "
                    "local paths are forbidden"
                )
        return v

    @model_validator(mode="after")
    def validate_no_reserved_decision_token(self) -> DecisionRequest:
        state_serialized = (
            self.state
            if isinstance(self.state, str)
            else json.dumps(self.state, ensure_ascii=False)
        )
        if DECISION_TOKEN in state_serialized:
            raise ValueError(f"Reserved token {DECISION_TOKEN!r} is forbidden in state")
        for name, q in self.questions.items():
            if DECISION_TOKEN in name or DECISION_TOKEN in q.instructions:
                raise ValueError(
                    f"Reserved token {DECISION_TOKEN!r} is forbidden in question {name!r}"
                )
            if isinstance(q.criteria, dict):
                for k, desc in q.criteria.items():
                    if DECISION_TOKEN in k or DECISION_TOKEN in desc:
                        raise ValueError(
                            f"Reserved token {DECISION_TOKEN!r} is forbidden in criteria of {name!r}"
                        )
            elif isinstance(q.criteria, list):
                if any(DECISION_TOKEN in label for label in q.criteria):
                    raise ValueError(
                        f"Reserved token {DECISION_TOKEN!r} is forbidden in criteria of {name!r}"
                    )
        return self


# ---------------------------------------------------------------------------
# Response Answer Variants
# ---------------------------------------------------------------------------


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
                raise ValueError(
                    f"probability for {opt!r} must be finite and in [0.0, 1.0] (got {p})"
                )
        if self.decision not in self.probabilities:
            raise ValueError(f"decision {self.decision!r} missing from probabilities keys")
        total = sum(self.probabilities.values())
        if not math.isclose(total, 1.0, rel_tol=1e-4, abs_tol=1e-4):
            raise ValueError(f"probabilities must sum to 1.0 (got {total})")
        expected_decision = argmax_lexical(self.probabilities)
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
    ChoiceAnswer | ScoreAnswer | NoulAnswer,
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
