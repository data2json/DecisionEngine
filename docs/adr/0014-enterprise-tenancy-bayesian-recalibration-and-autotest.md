---
id: 14
title: Enterprise Multi-Tenancy, Bayesian-Shrunk Recalibration, and Golden-Set Auto-Test
status: accepted
date: 2026-12-03
deciders:
  - essobi
okr: OKR-2026-Q4-1
rfc: RFC-0004
---

## Context

Production deployments require tenant isolation, RBAC API keys, PII redaction, outbound signed webhooks, observability, and safe automated promotion/calibration loops that do not overfit on small review batches.

## Decision

1. Add `tenants`, `api_keys` (SHA-256 hashed with roles `viewer | reviewer | operator | admin`), `webhook_deliveries`, and `tenant_id` scoping (`alembic/versions/0006_enterprise_phases_3_to_5.py`), alongside regex PII redaction + TTL retention purge (`redaction.py`), optional OpenTelemetry spans (`telemetry.py`), HMAC-SHA256 webhooks (`webhooks.py`), Python/TypeScript SDKs, and a Kubernetes Helm chart.
2. Apply Bayesian shrinkage (`prior_weight = 50.0`) toward the active model's temperature in `POST /eval/recalibrate` so small review batches gently nudge `T` instead of collapsing to the lower search bound (`0.25`).
3. Add `POST /pipelines/{name}/{version}/autotest` to score candidate pipeline versions against golden `EvalSample` rows, report per-field regressions, and optionally auto-promote when `accuracy >= min_accuracy`.

## Consequences

- Safe, repeatable calibration updates and automated regression gating before pipeline promotion.
- Full test suite achieves **81% total coverage** (39/39 passing inside `decisionengine-gpu-worker`, including `continuous.py` at 78% and `engine.py` at 60%).
