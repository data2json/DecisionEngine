---
id: 2
title: DecisionEngine DSL (.de) Specification and Mermaid Projection
status: accepted
date: 2026-12-02
authors:
  - essobi
  - antigravity
okr: OKR-2026-Q4-1
adrs:
  - 10
supersedes: []
---

## Summary

Formalize the **`.de` Decision DSL** as the human-authored, git-friendly source language for `DecisionGraphSpec` DAGs, and define a deterministic **Mermaid (`flowchart TD`) projection** (`to_mermaid(graph, trace=None)`) for documentation, CLI inspection (`de diagram`), and Workbench visualization.

## Motivation

Hand-authoring raw `DecisionGraphSpec` JSON is verbose and error-prone, while pure visual form builders become unwieldy for multi-hop cascades with confidence-gated routing. Conversely, diagramming languages (Mermaid, PlantUML) lack ergonomics for dense question criteria, regex extractors, and typed tool parameter bindings. A small indentation-based DSL solves authoring, while projecting to Mermaid solves visualization.

## Design

### 1. `.de` Grammar Summary
- **Header:** `graph <name> [v<int>]:`
- **Extract Node:**
  - Single-line: `extract <target> as <ipv4|email|url|regex|path> ["<pattern>"]`
  - Multi-line block: `extract:` followed by indented `<target> as <kind> ["<pattern>"]` lines.
- **Decision Node:**
  - `decide <id> [when <cond> [and <cond> ...]]:`
  - Indented questions: `<binary|noul|choice|score> <field> "<instructions>":`
  - Indented options: `<key>: "<description>"`
- **Tool Node:**
  - `tool <id> using <"static_name" | dot.path> [when <cond> ...]:`
  - Indented parameter bindings: `<arg> = <context.path>`
- **Conditions:** `<path> exists` or `<path> <==|!=|<|<=|>|>=|in> <literal>` joined by `and`.

### 2. Compilation & Validation
- `compile_dsl(source)` parses `.de` into `DecisionGraphSpec` and enforces all DAG invariants (acyclic, unique IDs, `max_nodes <= 16`, `max_depth <= 8`, strict Pydantic schemas), raising `DslSyntaxError` with line numbers on syntax errors.

### 3. Mermaid Projection
- `to_mermaid(graph, trace=None) -> str` emits a valid `flowchart TD` diagram:
  - `extract` nodes as rectangles, `decision` nodes as diamonds (`{...}`), `tool` nodes as rounded rectangles.
  - Edge labels show `when` predicates.
  - When `trace` (`GraphRunTrace`) is supplied, executed nodes are highlighted with per-step latency and winning decisions/confidences.

## Alternatives Considered

- **Authoring directly in Mermaid / PlantUML:** Rejected because embedding multi-option descriptions, regexes, and parameter bindings inside diagram labels is unreadable and fragile.
- **CNCF Serverless Workflow / AWS States Language (ASL):** Rejected as primary authoring format due to JSON/YAML verbosity; can still be added as an export target later if needed.
