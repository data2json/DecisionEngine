"""Intern-Decision compatible prompt compiler for single-pass masked scoring."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from decision_engine.errors import RequestValidationError
from decision_engine.models import (
    ANSWER_SYMBOLS,
    DECISION_TOKEN,
    ChoiceQuestion,
    DecisionRequest,
    NoulQuestion,
    QuestionSpec,
    ScoreQuestion,
)

SYSTEM_PROMPT = (
    "You are a careful decision assistant. Use the state and decision schema in "
    "the user message to make the requested decisions. For every field, choose "
    "exactly one answer symbol (e.g. A, B, C, ...) from its listed options and "
    "return one valid JSON object mapping each field name to its chosen symbol. "
    "Use the field names and symbols exactly as given. Do not include "
    "explanations, Markdown, or extra text."
)

DEFAULT_NOUL_NO_DESC = "The answer is no (negative, or disagree with the claim)."
DEFAULT_NOUL_YES_DESC = "The answer is yes (affirmative, or align with the claim)."


@dataclass(frozen=True)
class CompiledRequest:
    messages: list[dict[str, Any]]
    fields: tuple[str, ...]
    symbols: dict[str, tuple[str, ...]]
    options: dict[str, tuple[tuple[str, str], ...]]


def extract_options(question: QuestionSpec) -> list[tuple[str, str]]:
    """Return ordered (option_value, description) pairs matching Intern-Decision semantics."""
    if isinstance(question, ChoiceQuestion):
        return [(str(k), str(v)) for k, v in question.criteria.items()]
    if isinstance(question, ScoreQuestion):
        if isinstance(question.criteria, list):
            return [(str(idx), str(label)) for idx, label in enumerate(question.criteria)]
        return [(str(k), str(v)) for k, v in question.criteria.items()]
    if isinstance(question, NoulQuestion):
        descriptions = question.criteria or {}
        yes_desc = next(
            (str(descriptions[k]) for k in descriptions if k.lower() in {"yes", "true", "1"}),
            DEFAULT_NOUL_YES_DESC,
        )
        no_desc = next(
            (str(descriptions[k]) for k in descriptions if k.lower() in {"no", "false", "0"}),
            DEFAULT_NOUL_NO_DESC,
        )
        return [("no", no_desc), ("yes", yes_desc)]
    raise RequestValidationError(f"Unsupported question type: {type(question).__name__}")


def compile_request(request: DecisionRequest, *, num_images: int = 0) -> CompiledRequest:
    """Compile a validated DecisionRequest into Intern-Decision chat messages and symbol maps."""
    fields: list[str] = []
    symbols: dict[str, tuple[str, ...]] = {}
    options_map: dict[str, tuple[tuple[str, str], ...]] = {}
    schema_lines: list[str] = []

    for field_name, q_spec in request.questions.items():
        opts = extract_options(q_spec)
        if len(opts) > len(ANSWER_SYMBOLS):
            raise RequestValidationError(
                f"At most {len(ANSWER_SYMBOLS)} single-token answer symbols are supported"
            )
        field_symbols = tuple(ANSWER_SYMBOLS[: len(opts)])
        fields.append(field_name)
        symbols[field_name] = field_symbols
        options_map[field_name] = tuple(opts)
        schema_lines.append(f"{field_name}: {q_spec.instructions}")
        for sym, (val, desc) in zip(field_symbols, opts, strict=True):
            schema_lines.append(f"    {sym} = {val}: {desc}")

    state_json = json.dumps(request.state, ensure_ascii=False, indent=2, sort_keys=False)
    user_text = (
        "Return one answer for every field using the supplied answer symbols.\n\n"
        "## State\n"
        f"{state_json}\n"
        "## Decision schema\n" + "\n".join(schema_lines)
    )
    if DECISION_TOKEN in user_text:
        raise RequestValidationError("Reserved decision marker appears in input evidence")

    if num_images > 0:
        user_content: str | list[dict[str, Any]] = [
            *({"type": "image"} for _ in range(num_images)),
            {"type": "text", "text": user_text},
        ]
    else:
        user_content = user_text

    skeleton = json.dumps(dict.fromkeys(fields, DECISION_TOKEN), ensure_ascii=False, indent=4)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
        {"role": "assistant", "content": skeleton},
    ]
    return CompiledRequest(
        messages=messages,
        fields=tuple(fields),
        symbols=symbols,
        options=options_map,
    )
