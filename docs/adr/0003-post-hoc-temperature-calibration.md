---
id: 3
title: Post-Hoc Temperature Calibration
status: accepted
date: 2026-12-02
deciders:
  - core-team
---

## Context

Raw softmax probabilities from fine-tuned LLMs are typically overconfident.

## Decision

Apply post-hoc temperature scaling $\text{softmax}(\log(p)/T)$ to candidate probabilities using the checkpoint's fitted temperature ($T = 1.99241824$ for `Intern-Decision-4B`).

## Consequences

- Improves Brier score and ECE across known-distribution and benchmark evaluations.
- Calibration parameters are reported in `response["calibration"]` for auditability.
