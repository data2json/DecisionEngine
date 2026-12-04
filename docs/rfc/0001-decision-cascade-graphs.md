---
id: 1
title: Decision Cascade Graphs with Deterministic Extraction and Tool Routing
status: accepted
date: 2026-12-02
authors:
  - essobi
  - antigravity
adrs:
  - 9
supersedes: []
---

## Summary

Introduce declarative, acyclic **Decision Cascade Graphs** (`DecisionGraphSpec`) composed of three node types—`extract`, `decision`, and `tool`—so decision outcomes can trigger follow-up questions, deterministic entity extraction, and allowlisted tool execution without ever letting the model generate free-form tool arguments.

## Motivation

Real-world decision workflows are rarely a single flat question set. A triage decision may reveal that an IP address, order ID, or account needs enrichment via an external tool, and the tool's output then informs a downstream policy decision. Letting an LLM generate arbitrary tool parameters reintroduces hallucination and injection risks. DecisionEngine should instead keep `POST /predict` as the atomic single-pass primitive and orchestrate multi-hop cascades deterministically.

## Design

- **Three Node Types:**
  1. `extract`: Deterministic programmatic extractors (`ipv4`, `email`, `url`, custom `regex`, or dot-path lookup) writing structured fields into `context.extracted`.
  2. `decision`: Single-pass `Intern-Decision` FP8 evaluation over `state` plus accumulated `context` (`extracted`, `decisions`, `tool_outputs`). May select which tool to invoke via a calibrated `choice` question.
  3. `tool`: Executes an allowlisted tool from `ToolRegistry` with parameters bound strictly from `context.extracted`, `state`, or `context.decisions` (never free-form model text), writing structured output into `context.tool_outputs[node_id]`.
- **Safe Conditional Routing:** Edges carry declarative JSON predicates (`==`, `!=`, `<`, `<=`, `>`, `>=`, `exists`, `in`) evaluated against `extracted.*`, `decisions.*`, or `tool_outputs.*`.
- **Hard Guardrails:** Acyclic DAG validation (Kahn's algorithm), `max_nodes <= 16`, `max_depth <= 8`, and strict allowlist enforcement.
- **REST Surface:** `POST /graphs`, `GET /graphs`, `POST /graphs/{name}/run`, and `POST /graphs/run`.

## Alternatives Considered

- **Free-form agent loop (ReAct / tool-calling generation):** Rejected because it sacrifices single-pass calibrated probabilities, increases latency, and allows hallucinated tool parameters.
- **Hardcoded Python pipelines per use case:** Rejected because teams need declarative, inspectable, versionable graphs operable via REST, CLI, and Workbench UI.
