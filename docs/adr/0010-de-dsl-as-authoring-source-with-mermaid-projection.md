---
id: 10
title: Use .de DSL as Authoring Source with Mermaid Projection
status: accepted
date: 2026-12-02
deciders:
  - essobi
  - antigravity
okr: OKR-2026-Q4-1
rfc: RFC-0002
supersedes: []
---

## Context

Decision Cascade Graphs (`RFC-0001`, `ADR-0009`) need both a concise, version-controllable authoring format for engineers/CLI and a standard visual representation for documentation and the Workbench UI.

## Decision

Adopt the indentation-based `.de` DSL (`src/decision_engine/dsl.py`) as the primary human-authored source compiling 1-to-1 into `DecisionGraphSpec`, and provide a deterministic Mermaid (`flowchart TD`) projection (`to_mermaid`) for visualization and execution-trace rendering.

## Consequences

- **Positive:** 5–10× more concise than raw JSON; diff-friendly in git; zero external parser dependencies; standard Mermaid diagrams render natively in GitHub, docs, CLI, and Workbench UI.
- **Trade-offs:** Requires maintaining the `.de` parser in sync with `DecisionGraphSpec` extensions (mitigated by round-trip unit tests over `examples/dsl/*.de`).
