---
id: 7
title: PostgreSQL Backend with SQLModel, Alembic, and SKIP LOCKED Job Queue
status: accepted
date: 2026-12-02
deciders:
  - decision-engine-team
supersedes: []
---

## Context

DecisionEngine requires durable persistence for decision audit logs, asynchronous GPU job execution, reusable question schema and model configuration registries, and evaluation/calibration datasets. Introducing separate infrastructure (such as Redis/Celery alongside a relational database) adds operational overhead and split-brain failure modes.

## Decision

Use **PostgreSQL** as the single operational datastore, accessed via **SQLModel** with **Alembic** migrations:

1. **Audit Log:** Persist every decision request, response, timing breakdown, and calibration metadata.
2. **Async Job Queue:** Implement job claiming via `SELECT ... FOR UPDATE SKIP LOCKED` paired with PostgreSQL `LISTEN/NOTIFY` for low-latency worker wakeup.
3. **Dual HTTP Interface:** Expose both synchronous (`POST /predict`) and asynchronous (`POST /jobs`, `GET /jobs/{id}`) FastAPI endpoints alongside the Python library.
4. **Registries & Evaluation:** Store reusable question schemas/templates, model/calibration configs, and evaluation ground-truth datasets in PostgreSQL.

## Consequences

- **Positive:** Single transactional datastore eliminates distributed queue/DB synchronization bugs; `SKIP LOCKED` provides safe concurrent GPU worker claiming; SQLModel unifies Pydantic v2 validation and SQLAlchemy ORM models.
- **Negative:** High-throughput job polling requires careful index design on job status/created_at and connection pool sizing.
