# DecisionEngine — Project Status

**Last Updated:** 2026-12-04

---

## Completed

### 1. Specifications & Governance
- Specs: [ARCHITECTURE.md](ARCHITECTURE.md), [HOW_TO_WRITE_DSL.md](HOW_TO_WRITE_DSL.md), [DATA_MODELS.md](DATA_MODELS.md), [ABI_SPEC.md](ABI_SPEC.md), [README.md](README.md).
- Governance: **14 ADRs** ([docs/adr/](docs/adr/)), **4 RFCs** ([docs/rfc/](docs/rfc/)), **1 Active OKR** ([OKR-2026-Q4-1](docs/okr/2026-Q4-1-enterprise-decision-platform.md)).
- CI Workflows: [.github/workflows/ci.yml](.github/workflows/ci.yml) (`ruff` + `scripts/lint_dsl.py` + `pytest`) and [.github/workflows/docs-lint.yml](.github/workflows/docs-lint.yml) (ADR/RFC/OKR linters).

### 2. Runtime FP8 Model & Calibration
- Published public FP8 Per-Row checkpoint [`essobi/Intern-Decision-4B-FP8`](https://huggingface.co/essobi/Intern-Decision-4B-FP8) (`5.2 GB` single `model.safetensors`, original `chat_template.jinja` / licenses / annotated model card preserved, cached locally for `HF_HUB_OFFLINE=1`).
- Fitted post-hoc temperature calibration (`T = 1.550646`) via [scripts/fit_calibration.py](scripts/fit_calibration.py), reducing FP8 ECE by `57.9%` (`0.0601` → **`0.0253`**); saved to [calibrations/intern-decision-4b-fp8.json](calibrations/intern-decision-4b-fp8.json) with SHA-256 checkpoint verification.
- E2E RTX 4090 benchmark across all 7 `accuracy-v1` splits: **90.09%** vs. **90.02%** BF16 (+0.07 pp), **0 errors**, **40.5 q/s** overall (**2,431 q/min**, **145,835 q/hr**), **81.6 q/s** multi-question peak (`~20 ms` amortized).

### 3. `.de` Decision DSL, Semantic Linter & Enterprise Runtime
- **Compiled `.de` Decision DSL ([dsl.py](src/decision_engine/dsl.py), [graph.py](src/decision_engine/graph.py)):** `extract` → `stop` → `decide` → `tool` (`@tool` catalog in [tools.py](src/decision_engine/tools.py)) → `review` DAGs, Mermaid projection (`de diagram`), versioned pipeline lifecycle, and **Offline Shadow Replay** (`POST /pipelines/{name}/{version}/replay`).
- **Static + Semantic `.de` Linter ([scripts/lint_dsl.py](scripts/lint_dsl.py)):** 13 deterministic rules (`DE000`–`DE012`) validating context namespaces, answer attributes, option domains, string-vs-int `score` guards, unanchored `probabilities.<opt> < τ` warnings, dead/unreachable nodes, regex syntax, guard-narrowed dynamic `tool_from`, `@tool` parameter signatures, and fenced Markdown snippets (`de validate --check-tools --strict --markdown`).
- **Air-Gapped Workbench UI ([ui.py](src/decision_engine/ui.py)):** Zero-egress local web UI at `/ui` (`/ui/workbench.css` bundled offline with zero external CDN dependencies) covering Playground, Pipelines, HITL Review Queue (`REVIEW_CONFIDENCE_THRESHOLD` → `EvalSample`), Jobs & Audit, Models, and Eval/Bayesian Recalibration.
- **Enterprise Governance & Tenancy:** Tenant-scoped RBAC, PII redaction, OpenTelemetry hooks, HMAC-signed webhooks, and generated Python/TypeScript SDKs ([sdk/](sdk/)).

### 4. Red vs. Blue PTES Cyber-Ops Arena
- **Modular Closed-Loop Arena ([scripts/arena_core.py](scripts/arena_core.py)):** Single shared async engine powering `:8090` ([arena_web.py](scripts/arena_web.py)), TrueColor Rich TUI ([pew_pew_tui.py](scripts/pew_pew_tui.py)), and HF TRL trace export ([arena_trace_gen.py](scripts/arena_trace_gen.py)) — verified at **100.0% target-touch (`84/84`)**, **`4/4` RED batch sweeps** (`30` GPU passes / `98` head decisions), **`31/31` BLUE autonomy**, and **`0` loops** across 11 scrambled-port containers in **37.46s** ([traces/arena_shuffled_11.jsonl](traces/arena_shuffled_11.jsonl)).

---

## Verification

- `uv run --extra dev ruff check src tests scripts/quantize_fp8.py scripts/lint_dsl.py scripts/arena_core.py`: **Passed**
- `uv run python scripts/lint_dsl.py`: **13 `.de` files + Markdown blocks validated (`0` errors, `0` warnings)**
- `uv run --extra dev pytest`: **53+ passed**
- Governance linters (`lint_adrs.py`, `lint_rfcs.py`, `lint_okrs.py`): **14 ADRs, 4 RFCs, 1 OKR passed**
