---
id: OKR-2026-Q4-1
title: Deliver Enterprise FP8 Decision Platform with Cascades and HITL Review
quarter: 2026-Q4
status: active
date: 2026-12-02
owner: essobi
key_results:
  - "KR1: Ship runtime FP8 checkpoint (essobi/Intern-Decision-4B-FP8) matching BF16 macro accuracy (>=90.0%) with fitted calibration ECE < 0.03"
  - "KR2: Persist versioned Decision Cascade Graphs (extract/decision/tool) in PostgreSQL 16 with deterministic offline shadow replay"
  - "KR3: Launch HITL Review Queue with automatic EvalSample feedback loop, Workbench UI (/ui), and de CLI + speedcheck"
  - "KR4: Complete multi-tenant RBAC, sandboxed HTTP tool connectors, OpenTelemetry tracing, and remote GitHub CI"
rfcs:
  - RFC-0001
  - RFC-0002
  - RFC-0003
  - RFC-0004
adrs:
  - 7
  - 8
  - 9
  - 10
  - 11
  - 12
  - 13
  - 14
---

## Objective

Evolve DecisionEngine from a single-pass inference service into an enterprise-ready, calibrated FP8 decision platform supporting multi-hop deterministic cascades, offline shadow replay, human-in-the-loop review, and full observability.

## Key Results & Verification

- **KR1 (Done):** Published `essobi/Intern-Decision-4B-FP8` (90.09% vs 90.02% BF16 across 7 `accuracy-v1` splits, 0 errors, 40.5 q/s overall / 81.6 q/s peak) with fitted calibration `T=1.550646` (ECE `0.0253`).
- **KR2 (Done):** Implemented `DecisionGraphSpec` + `GraphRunner` (`extract`, `decision`, `tool`), PostgreSQL migrations `0002_graphs_and_runs`, version promotion, and `POST /graphs/{name}/{version}/replay` with recorded tool outputs.
- **KR3 (Done):** Implemented `ReviewTask` (`0003_review_queue`), auto-escalation below confidence threshold, `EvalSample` feedback loop, HTMX+Tailwind Workbench UI (`/ui`), and `de` CLI (`speedcheck`, `predict`, `jobs`, `schemas`, `models`, `audit`).
- **KR4 (Done — pending `origin` remote push):** Completed multi-tenant RBAC (`tenants`, `api_keys`), PII redaction & retention purge, shadow routing & KL-divergence metrics, optional OpenTelemetry spans, HMAC-SHA256 webhooks, Python/TS SDKs, Helm chart, unified `/pipelines` + code-defined `@tool` catalog, Bayesian-shrunk recalibration, golden-set Auto-Test, and **81% total test coverage** (39/39 passing in `decisionengine-gpu-worker`).
