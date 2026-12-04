---
id: 9
title: Deterministic Extract-Decision-Tool Cascade DAGs
status: accepted
date: 2026-12-02
deciders:
  - essobi
  - antigravity
rfc: RFC-0001
supersedes: []
---

## Context

Decision outcomes frequently lead to follow-up questions and external data enrichment (e.g., extracting an IP address from `state`, selecting an enrichment tool, and making a final policy decision over the tool's output). We need multi-hop cascades without reintroducing free-form generation or model-authored tool arguments.

## Decision

Adopt acyclic `DecisionGraphSpec` DAGs with three strict node types (`extract`, `decision`, `tool`), declarative non-`eval` edge predicates, and programmatic parameter binding from `state` / `context.extracted` / `context.decisions` into an allowlisted `ToolRegistry`.

## Consequences

- **Positive:** Preserves DecisionEngine's zero-generation, calibrated-probability guarantees across multi-hop workflows; eliminates hallucinated tool arguments; produces a full, auditable per-node execution trace.
- **Trade-offs:** Tools must be explicitly registered and accept structured parameters bound from deterministic extractors or state paths.
