---
id: 12
title: Dual-Path GPU Worker (Direct Internal HTTP + Batched SKIP LOCKED Commits)
status: accepted
date: 2026-12-02
deciders:
  - essobi
  - antigravity
okr: OKR-2026-Q4-1
supersedes: []
---

## Context

Proxying interactive synchronous `/predict` and `/graphs/run` requests through PostgreSQL `decision_jobs` polling added ~500–800 ms of DB round-trip overhead, while per-job `session.commit()` calls in `worker.py` throttled durable async batch throughput.

## Decision

1. Expose an internal HTTP endpoint (`POST /infer` on port `8001`) directly on `gpu-worker` backed by its shared `ContinuousBatchEngine`, and route synchronous `/predict` / `/graphs/run` from `api` via `GPU_WORKER_URL=http://gpu-worker:8001` using a pooled `httpx.Client`.
2. Retain PostgreSQL `SKIP LOCKED` + `LISTEN/NOTIFY` for durable async `/jobs`, but commit all completed jobs and `DecisionAuditLog` rows in a single transaction per batch (`max_batch_size=16`).

## Consequences

- **Positive:** Interactive sync RTT drops to ~100–200 ms with zero VRAM on `api`; durable async `/jobs` keeps full ACID guarantees with minimal Postgres transaction overhead; zero extra broker infrastructure required.
- **Trade-offs:** `gpu-worker` runs a lightweight internal Uvicorn thread on port `8001` (internal Docker network only, not exposed to host).
