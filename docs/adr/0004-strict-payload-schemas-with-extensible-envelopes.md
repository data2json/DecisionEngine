---
id: 4
title: Strict Payload Schemas with Extensible Envelopes
status: accepted
date: 2026-12-02
deciders:
  - core-team
---

## Context

The engine must strictly validate user inputs and typed answer payloads while remaining compatible with Jev response envelopes and local HF telemetry.

## Decision

Use Pydantic v2 `extra="forbid", strict=True` on `DecisionRequest`, all `QuestionSpec` variants, and all `AnswerSpec` variants; use `extra="allow", strict=True` on `DecisionResponse` and `UsageStats`.

## Consequences

- Prevents silent schema drift in question/answer contracts.
- Allows Jev fields (`prompt_tokens`, `total_tokens`) and local extensions (`backend`, `timing`, `calibration`) without breaking validation.
