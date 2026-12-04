---
id: 1
title: Single-Pass Masked-Next-Token Candidate Scoring
status: accepted
date: 2026-12-02
deciders:
  - core-team
---

## Context

Autoregressive generation (`generate()`) for multi-field structured JSON introduces high latency, format drift, and uncalibrated confidence scores.

## Decision

Render a complete assistant JSON skeleton with one `<decision>` placeholder per question and run a **single causal forward pass**. Read logits at the token position immediately before each `<decision>` placeholder and apply softmax strictly over that field's allowed candidate symbols.

## Consequences

- Low, predictable latency (~44 ms mean on RTX 4090 for 4B).
- Zero JSON syntax errors or hallucinated options.
- `output_tokens` and `decision_count` both equal `len(questions)`.
