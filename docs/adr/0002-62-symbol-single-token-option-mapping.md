---
id: 2
title: 62-Symbol Single-Token Option Mapping
status: accepted
date: 2026-12-02
deciders:
  - core-team
---

## Context

Multi-token option labels cannot be compared cleanly in a single next-token logit slice.

## Decision

Map each question's options in insertion order to single-token symbols `A–Z`, `a–z`, `0–9`, capping every `choice` and `score` question at 62 options.

## Consequences

- Every option corresponds to exactly one vocabulary ID.
- Requests with `> 62` options (or `< 2` options) are rejected at validation time.
