---
id: 5
title: Hard Context-Length Rejection Without Truncation
status: accepted
date: 2026-12-02
deciders:
  - core-team
---

## Context

Silently truncating `state`, `questions`, or the JSON skeleton would corrupt `<decision>` placeholder alignment or drop decision criteria.

## Decision

Enforce a hard `max_length = 8192` token ceiling across the full rendered prompt (system prompt + state + schema + JSON skeleton + image tokens). Reject any request exceeding 8,192 tokens.

## Consequences

- Guarantees prompt integrity and deterministic placeholder indexing.
- Callers must manage state summarization or chunking upstream.
