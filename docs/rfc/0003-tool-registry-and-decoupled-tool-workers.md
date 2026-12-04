---
id: 3
title: Persistent Tool Definition Registry and Decoupled CPU Tool Workers
status: accepted
date: 2026-12-02
authors:
  - essobi
  - antigravity
okr: OKR-2026-Q4-1
adrs:
  - 11
supersedes: []
---

## Summary

Introduce a PostgreSQL-backed `ToolDefinition` registry (`tool_registry`) mapping decision tool labels to typed parameter schemas and executable targets (`python`, `http`, or `worker`), alongside a decoupled CPU **Tool Worker** (`decision_engine.tool_worker`) consuming `tool_jobs` via `SKIP LOCKED`.

## Motivation

Hardcoding tool handlers in the API process couples external network/IO latency to the GPU inference tier and prevents operators from registering, testing, and auditing tool bindings declaratively. Decoupling tool definitions and CPU execution keeps GPU workers saturated on FP8 continuous batching while enforcing strict allowlists, timeouts, and secret-reference isolation.

## Design

- **`tool_registry` table:** Stores `name`, `kind` (`python | http | worker`), `target` (handler key or URL template), `http_method`, `params_schema`, `timeout_s`, `max_response_bytes`, `enabled`, and `description`.
- **`tool_jobs` table:** Async queue claimed by CPU `tool_worker` processes via `SELECT ... FOR UPDATE SKIP LOCKED`.
- **Execution Safety:** `http` tools format URL templates from validated params, resolve `secret://ENV_NAME` headers at runtime without storing secrets in Postgres, and enforce strict timeouts and response byte caps.
- **Workbench UI:** New **Tools** tab for registering tool mappings and test-firing tools with sample parameters.

## Alternatives Considered

- **Running tools directly inside the GPU worker process:** Rejected because slow or stalled external HTTP/DB calls would starve expensive GPU VRAM and continuous batching queues.
