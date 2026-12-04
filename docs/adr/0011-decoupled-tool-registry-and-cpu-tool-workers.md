---
id: 11
title: Decoupled Tool Definition Registry and CPU Tool Workers
status: accepted
date: 2026-12-02
deciders:
  - essobi
  - antigravity
okr: OKR-2026-Q4-1
rfc: RFC-0003
supersedes: []
---

## Context

Decision Cascade Graphs (`RFC-0001`, `ADR-0009`) allow models to select tools as calibrated choices while binding parameters programmatically. We need a persistent, auditable way to map tool labels to executables and isolate IO-bound tool execution from GPU inference workers.

## Decision

Persist tool mappings in `tool_registry` (`ToolDefinition`) with typed `params_schema`, and execute async tool invocations on a dedicated CPU `decision_engine.tool_worker` pool consuming `tool_jobs` via `SKIP LOCKED`.

## Consequences

- **Positive:** GPU workers stay dedicated to FP8 inference; operators can register, inspect, and test-fire tools via REST and the Workbench **Tools** tab; secrets stay outside the database via `secret://` references.
- **Trade-offs:** Adds a second lightweight worker process (`tool_worker`) for async tool workloads.
