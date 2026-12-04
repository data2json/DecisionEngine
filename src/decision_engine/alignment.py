"""Runtime cross-model alignment validator between DecisionRequest and DecisionResponse."""

from __future__ import annotations

import math
from typing import Any

from decision_engine.errors import SchemaAlignmentError
from decision_engine.models import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionRequest,
    DecisionResponse,
    NoulAnswer,
    NoulQuestion,
    ScoreAnswer,
    ScoreQuestion,
)


def validate_response_against_request(
    request: DecisionRequest,
    response: DecisionResponse | dict[str, Any],
) -> DecisionResponse:
    """Verify that a DecisionResponse aligns strictly with its originating DecisionRequest."""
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
        raise SchemaAlignmentError(f"Answer keys mismatch: missing={missing}, extra={extra}")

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
            if not isinstance(ans, ChoiceAnswer):
                raise SchemaAlignmentError(f"[{field_name}] Expected ChoiceAnswer")
            expected_opts = list(q_spec.criteria.keys())
            actual_opts = list(ans.probabilities.keys())
            if actual_opts != expected_opts:
                raise SchemaAlignmentError(
                    f"[{field_name}] Choice option mismatch: expected={expected_opts}, got={actual_opts}"
                )

        elif isinstance(q_spec, ScoreQuestion):
            if not isinstance(ans, ScoreAnswer):
                raise SchemaAlignmentError(f"[{field_name}] Expected ScoreAnswer")
            expected_legend = (
                {str(i): label for i, label in enumerate(q_spec.criteria)}
                if isinstance(q_spec.criteria, list)
                else dict(q_spec.criteria)
            )
            if list(ans.probabilities.keys()) != list(expected_legend.keys()):
                raise SchemaAlignmentError(
                    f"[{field_name}] Score bucket keys mismatch: "
                    f"expected={list(expected_legend.keys())}, got={list(ans.probabilities.keys())}"
                )
            if (
                list(ans.legend.keys()) != list(expected_legend.keys())
                or ans.legend != expected_legend
            ):
                raise SchemaAlignmentError(
                    f"[{field_name}] Score legend mismatch: expected={expected_legend}, got={ans.legend}"
                )

            expected_ev = sum(float(k) * p for k, p in ans.probabilities.items())
            if not math.isclose(ans.score, expected_ev, rel_tol=1e-4, abs_tol=1e-4):
                raise SchemaAlignmentError(
                    f"[{field_name}] Expected score {ans.score} diverges from sum(v*p)={expected_ev}"
                )

        elif isinstance(q_spec, NoulQuestion):
            if not isinstance(ans, NoulAnswer):
                raise SchemaAlignmentError(f"[{field_name}] Expected NoulAnswer")
            if list(ans.probabilities.keys()) != ["no", "yes"]:
                raise SchemaAlignmentError(
                    f"[{field_name}] Noul option order must be ['no', 'yes'], "
                    f"got={list(ans.probabilities.keys())}"
                )

    return parsed
