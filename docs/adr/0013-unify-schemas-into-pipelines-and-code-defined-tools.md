---
id: 13
title: Unify Schemas into 1-Node Pipelines and Make Tools Code-Defined
status: accepted
date: 2026-12-03
deciders:
  - essobi
okr: OKR-2026-Q4-1
rfc: RFC-0004
---

## Context

DecisionEngine previously maintained two separate versioned registries (`schema_registry` at `/schemas` and `decision_graphs` at `/graphs`) plus a database-backed UI form for registering executable tools. In practice, a single-shot schema is a 1-node decision pipeline, and executable tools belong in git-versioned Python code.

## Decision

1. Drop `schema_registry` (`alembic/versions/0007_drop_schema_registry.py`) and `/schemas` routes; unify all single-shot and multi-hop workflows under `/pipelines` (`DecisionGraphRecord`), with `demo_state` stored on `DecisionGraphSpec` and inline Edge `when`-filter editing in the Workbench UI.
2. Define executable tools in Python via `@tool` (`src/decision_engine/tools.py`, loadable via `DECISION_TOOL_MODULES`), and simplify the Workbench Tools tab to a read-only catalog (`GET /tools/catalog`) + live tester (`POST /tools/{name}/invoke`).

## Consequences

- One versioning, promotion, rollback, shadow-replay, and auto-test lifecycle for all decisions.
- Tools are code-reviewed, unit-tested, and deployed with the application rather than hand-typed into a DB form.
