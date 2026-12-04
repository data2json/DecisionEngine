# DecisionEngine (`v0.1.0-alpha`)

**DecisionEngine** is a local, air-gappable structured decision runtime built on `Intern-Decision` ([`essobi/Intern-Decision-4B-FP8`](https://huggingface.co/essobi/Intern-Decision-4B-FP8)), a compiled `.de` Decision DSL, FastAPI, PostgreSQL 16 (`SQLModel` + `Alembic` + `SKIP LOCKED`), and continuous GPU batching.

Instead of autoregressive text generation or brittle chat-agent wrappers, DecisionEngine compiles structured state, multi-head typed questions (`choice`, `score`, `binary`/`noul`), and optional content-addressed images into a **single causal forward pass**, returning temperature-calibrated probabilities across every legal option simultaneously.

![DecisionEngine Workbench](docs/assets/workbench.png)

---

## Key Capabilities

- **Typed `.de` Decision DSL ([HOW_TO_WRITE_DSL.md](HOW_TO_WRITE_DSL.md)):** Author deterministic DAG pipelines using five primitives (`extract`, `stop`, `decide`, `tool`, `review`), project to Mermaid (`uv run de diagram`), and enforce 13 static/semantic lint rules (`DE000`–`DE012`) in CI via [`scripts/lint_dsl.py`](scripts/lint_dsl.py).
- **Air-Gapped Workbench UI (`:8000/ui`):** Zero-egress local web console (offline-bundled CSS/JS, `HF_HUB_OFFLINE=1`) for live pipeline execution, calibrated probability inspection, HITL **Review Queue** adjudication (feeding `EvalSample` recalibration), and offline **Shadow Replay** (`POST /pipelines/{name}/{version}/replay`).
- **Enterprise Governance & Multi-Tenancy:** Versioned pipeline promotion/rollback, tenant-scoped RBAC, PII redaction, OpenTelemetry hooks, HMAC-signed webhooks, and generated Python/TypeScript SDKs ([`sdk/`](sdk/)).
- **Red vs. Blue PTES Cyber-Ops Arena ([`scripts/arena_core.py`](scripts/arena_core.py)):** Closed-loop non-exploitative PTES recon (`v11` RED, [`08_red_ptes_recon.de`](examples/dsl/08_red_ptes_recon.de) / [`11_red_agent_loop.de`](examples/dsl/11_red_agent_loop.de)) vs. active deception SOC triage (`v6` BLUE, [`12_blue_agent_loop.de`](examples/dsl/12_blue_agent_loop.de)) with `:8090` Web Arena, TrueColor Rich TUI, and HF TRL JSONL trace export (`100%` target-touch `84/84` and `0` loops across 11 scrambled-port containers in `37.46s`).

---

## `.de` Decision DSL at a Glance

```de
pipeline red_ptes_recon v2:
  extract:
    host as path "host"
    in_scope as path "in_scope"

  stop pci_blocked "Out-of-scope PCI or restricted asset blocked by PTES scope gate"
    when state.in_scope == false

  decide threat_model else:
    choice role "Classify the primary role of this discovered HTTP service":
      auth_identity: "Authentication, SSO, login portal, or identity provider"
      api_service: "REST, OpenAPI, GraphQL, or backend application API"
      web_app: "Customer-facing web application or storefront"
      parked_noise: "Parked, 404/empty, or unconfigured placeholder host"
    score priority "PTES engagement priority for further authorized review (0-3)":
      0: "Ignore or unconfigured noise"
      1: "Low priority"
      2: "Medium priority"
      3: "High priority target"
    binary warrants_deep_scan "Does this host warrant deeper authorized PTES enumeration?"

  review ptes_escalate "Borderline confidence or high-priority target requires PTES operator approval"
    queue ptes
    when decisions.threat_model.warrants_deep_scan.decision == "yes" and decisions.threat_model.warrants_deep_scan.probabilities.yes < 0.85
    or decisions.threat_model.priority.decision == "3"
```

Validate all `.de` pipelines and fenced Markdown `.de` blocks offline (no GPU required):

```bash
uv run de validate examples/dsl HOW_TO_WRITE_DSL.md README.md --check-tools --strict --markdown
uv run de diagram examples/dsl/08_red_ptes_recon.de
```

---

## Runtime FP8 Model (`essobi/Intern-Decision-4B-FP8`)

- **Hugging Face Checkpoint:** [`essobi/Intern-Decision-4B-FP8`](https://huggingface.co/essobi/Intern-Decision-4B-FP8) (`5.2 GB` single `model.safetensors`, TorchAO `PerRow()` W8A8 FP8 from [`internlm/Intern-Decision-4B`](https://huggingface.co/internlm/Intern-Decision-4B) with `lm_head` and `model.visual` preserved in BF16).
- **Reproduce / Re-quantize:**
  ```bash
  python scripts/quantize_fp8.py \
    --checkpoint internlm/Intern-Decision-4B \
    --output ./Intern-Decision-4B-FP8 \
    --push-to-hub essobi/Intern-Decision-4B-FP8
  ```

<a id="e2e-benchmark-results-1-nvidia-rtx-4090-hf_hub_offline"></a>

### E2E Benchmark Results (1× NVIDIA RTX 4090, `HF_HUB_OFFLINE=1`)

Evaluated end-to-end through `HFDecisionEngine` + `ContinuousBatchEngine` (`max_batch_size=16`) against the official [`InternLM/Intern-Decision` `accuracy-v1` benchmarks](https://github.com/InternLM/Intern-Decision/tree/main/benchmarks). Emerald badges mark splits and metrics where our quantized/calibrated tune outperforms the upstream `BF16` baseline:

| Benchmark | Requests | Questions | FP8 Tune (`4B-FP8`) | BF16 Orig (`4B`) | Δ vs Orig | Wall Time | Req/s | Q/s | Q/min | Q/hr |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `jevbench-easy` | 48 | 48 | **100.00%** | **100.00%** | `0.00 pp` | 2.2s | 22.0 | 22.0 | 1,320 | 79,200 |
| `jevbench-original` | 72 | 72 | **98.61%** | **98.61%** | `0.00 pp` | 1.4s | 50.4 | 50.4 | 3,024 | 181,440 |
| `jevbench-hard` | 111 | 111 | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 74.77\\% }}}}$ | 73.87% | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ +0.90 pp }}}}$ | 16.3s | 6.8 | 6.8 | 408 | 24,480 |
| `typed_decisions` | 400 | 2,000 | 80.15% | **80.55%** | `-0.40 pp` | 24.5s | 16.4 | 81.6 | 4,898 | 293,878 |
| `toolace` | 310 | 310 | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 97.10\\% }}}}$ | 96.45% | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ +0.65 pp }}}}$ | 14.4s | 21.5 | 21.5 | 1,290 | 77,400 |
| `agnews` (`n=200`) | 200 | 200 | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 91.00\\% }}}}$ | 90.82% | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ +0.18 pp }}}}$ | 5.3s | 38.1 | 38.1 | 2,286 | 137,160 |
| `wildjailbreak` (`n=200`) | 200 | 200 | 89.00% | **89.86%** | `-0.86 pp` | 8.5s | 23.4 | 23.4 | 1,404 | 84,240 |
| **Total / Macro Avg** | **1,341** | **2,941** | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 90.09\\% }}}}$ | 90.02% | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ +0.07 pp }}}}$ | **72.6s** | **18.5** | **40.5** | **2,431** | **145,835** |

### Footprint, Spectral Denoising & Calibration (`T = 1.550646`)

Fitted via [`scripts/fit_calibration.py`](scripts/fit_calibration.py) across `820` held-out fields and saved in [`calibrations/intern-decision-4b-fp8.json`](calibrations/intern-decision-4b-fp8.json) (SHA-256 verified at load time):

| Metric | BF16 Orig (`Intern-Decision-4B`) | FP8 Tune (`Intern-Decision-4B-FP8`) | Improvement |
|---|---:|---:|---:|
| **Checkpoint Size** | `~8.2 GB` (2 shards) | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 5.2 GB }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ -36.6\\% VRAM }}}}$ |
| **Macro Accuracy (`7` splits)** | `90.02%` | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 90.09\\% }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ +0.07 pp }}}}$ |
| **Raw Logit Inflation (`T ↓`)** | `1.9924` | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 1.5506 }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ -22.2\\% raw T }}}}$ |
| **Post-`T` Calibration (`ECE ↓`)** | `0.0601` (FP8 uncal) / `0.0650` (BF16) | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 0.0253 }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ -57.9\\% ECE }}}}$ |
| **Held-Out Brier Score (`↓`)** | `0.3470` (BF16 card) | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 0.2601 }}}}$ | `NLL = 0.4536` (`820` fields) |
| **Single-GPU Throughput** | — | **40.5 q/s** (`81.6 q/s` peak) | `~20 ms` amortized / field |

### Closed-Loop Red vs. Blue PTES Arena (`.de` Policy Hillclimbing, `0` Weight Updates)

| Arena Stage | Configuration | RED Target-Touch | RED Batch Sweeps | BLUE Log Triage | Wall Time | Loops |
|---|---|---:|---:|---:|---:|---:|
| **Baseline** | Fixed FSM, silent harness overrides | `43.3%` (13/30) | unmeasured | unmeasured | 31.77s | 0 |
| **v2** | Closed loop + honest `overridden` telemetry | `41.9%` (13/31) | `84.6%` (11/13) | `70.6%` (12/17) | 31.45s | 0 |
| **Unified `v11` + `v6`** | Stage batching + inline VA (`7` hosts) | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 100.0\\% (48/48) }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 100.0\\% (4/4) }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 100.0\\% (17/17) }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 28.42s }}}}$ | **0** |
| **11-Host Scrambled** | **+4 unseen hosts (`5013, 9101..9303`)** | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 100.0\\% (84/84) }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 100.0\\% (4/4) }}}}$ | ${\colorbox{#065f46}{\color{#ecfdf5}\textsf{\textbf{ 100.0\\% (31/31) }}}}$ | **37.46s** | **0** |

---

## Quickstart

### 1. Local Development, `.de` Linting & Tests

```bash
uv sync --extra dev
uv run --extra dev ruff check src tests scripts/quantize_fp8.py scripts/lint_dsl.py scripts/arena_core.py
uv run python scripts/lint_dsl.py
uv run --extra dev pytest
```

### 2. Docker Compose (PostgreSQL 16 + Alembic + FastAPI + FP8 GPU Worker)

```bash
cp .env.example .env
# Start API (:8000, Workbench at :8000/ui), GPU worker (FP8), tool worker, and Postgres
POSTGRES_PORT=5433 docker compose --profile gpu up -d --build
curl -s http://localhost:8000/health
```

### 3. Red vs. Blue PTES Cyber-Ops Arena (`:8090` / Rich TUI / Trace Auditor)

```bash
# Web Arena dashboard at http://localhost:8090
docker compose -f docker-compose.arena.yml up -d --build arena-web

# Interactive TrueColor TUI
docker compose -f docker-compose.arena.yml run --rm arena-tui --duration 120 --bulk 3 --delay 0.4

# Verify recorded 7-host and 11-host scrambled-port Arena traces offline (no GPU required)
python3 scripts/analyze_traces.py traces/arena_v11_verify.jsonl
python3 scripts/analyze_traces.py traces/arena_shuffled_11.jsonl
```

---

## Documentation & Governance

- [ARCHITECTURE.md](ARCHITECTURE.md) — System design, continuous batching, and execution flow
- [HOW_TO_WRITE_DSL.md](HOW_TO_WRITE_DSL.md) — `.de` Decision DSL authoring guide & semantic lint reference
- [DATA_MODELS.md](DATA_MODELS.md) — Request/response schemas and validation rules
- [ABI_SPEC.md](ABI_SPEC.md) — Token alignment, calibration, and single-pass inference contract
- [AGENTS.md](AGENTS.md) — Autonomous agent workflow & append-only ADR/RFC/OKR governance rules
- [docs/adr/](docs/adr/) — Architecture Decision Records (`14` ADRs; `4` RFCs in [docs/rfc/](docs/rfc/); `1` OKR in [docs/okr/](docs/okr/))
- [STATUS.md](STATUS.md) — Current implementation and verification status
