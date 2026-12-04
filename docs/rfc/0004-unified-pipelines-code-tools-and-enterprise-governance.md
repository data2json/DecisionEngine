---
id: 4
title: Unified Pipelines, Code-Defined Tools, and Enterprise Governance (Phases 3-5)
status: accepted
date: 2026-12-03
authors:
  - essobi
  - antigravity
okr: OKR-2026-Q4-1
adrs:
  - 13
  - 14
---

## Summary

Simplifies DecisionEngine's core object model by unifying `SchemaRegistry` into versioned **Pipelines** (`/pipelines`), moving executable tools to a code-defined `@tool` registry (`src/decision_engine/tools.py`), and completing Enterprise Phases 3–5 (multi-tenancy, RBAC API keys, PII redaction, shadow routing, OpenTelemetry, HMAC webhooks, Python/TypeScript SDKs, Helm chart, and automated golden-set Auto-Test with Bayesian-shrunk temperature recalibration).

## Motivation

- Maintaining both `schema_registry` (`/schemas`) and `decision_graphs` (`/graphs`) duplicated versioning, promotion, and UI workflows when a single-shot schema is simply a 1-node pipeline.
- Defining executable tools via a database UI form created operational friction and security surface; tools belong in version-controlled Python modules.
- Small-sample temperature refitting (e.g., 14 review fields) collapsed to the lower search bound (`T=0.25`) without prior shrinkage.

## Design

1. **Unified Pipelines (`/pipelines`):** Drop `schema_registry` (`0007_drop_schema_registry`), rename `/graphs` → `/pipelines`, persist `demo_state` in `DecisionGraphSpec`, and expose inline Edge `when`-filter editing + `.de` DSL compilation (`POST /pipelines/compile-dsl`).
2. **Code-Defined Tools:** Register Python callables via `@tool(name=...)` (auto-loaded from `DECISION_TOOL_MODULES`), exposed via read-only `GET /tools/catalog` and `POST /tools/{name}/invoke`.
3. **Enterprise Phases 3–5 (`0006_enterprise_phases_3_to_5`):**
   - `tenants`, `api_keys` (SHA-256 hashed, roles `viewer | reviewer | operator | admin`), PII redaction (`redaction.py`), and retention purge.
   - Shadow/canary routing (`PATCH /pipelines/{name}/{version}/shadow`), KL-divergence comparison, optional OpenTelemetry spans (`telemetry.py`), and expanded `/metrics`.
   - HMAC-SHA256 signed webhooks (`webhooks.py`), typed Python & TypeScript SDKs, and Kubernetes Helm chart (`deploy/helm/decision-engine/`).
   - Bayesian prior shrinkage (`prior_weight=50`) in `POST /eval/recalibrate` and automated golden-set `POST /pipelines/{name}/{version}/autotest` with optional `auto_promote`.
