---
id: 6
title: Runtime Request-Response Alignment Verification
status: accepted
date: 2026-12-02
deciders:
  - core-team
---

## Context

Independent validation of `DecisionResponse` does not catch key reordering, dropped/extra fields, `noul` key ordering drift, or expected-value calculation errors relative to the originating `DecisionRequest`.

## Decision

Provide `validate_response_against_request()` raising `SchemaAlignmentError` on any structural, ordering, type, option-key, legend, expected-value, or usage-count divergence.

## Consequences

- Protects downstream consumers that zip positional arrays or rely on exact option-key correspondence.
