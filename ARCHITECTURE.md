# DecisionEngine — System Architecture

## 1. Overview

**DecisionEngine** is a local, structured multimodal decision-making engine powered by the **Intern-Decision-4B** model (fine-tuned from `Qwen/Qwen3.5-4B`). Given a shared textual `state`, optional `images`, and a schema of named `questions`, the engine computes calibrated probability distributions for **all** questions in a **single causal forward pass**—without autoregressive text generation (`generate()`).

### Core Goals
- **Single-Pass Multi-Field Scoring**: Evaluate 1–16 independent structured questions in one forward pass using `InternLM/Intern-Decision` (`Qwen3_5ForConditionalGeneration`).
- **Deterministic & Calibrated Outputs**: Produce strictly typed JSON answers with post-hoc temperature-calibrated probability distributions.
- **Strict Contract Enforcement**: Validate request schemas, response payloads, reserved `<decision>` token guards, and request–response alignment at runtime.
- **Dual Runtime Interface**: Expose both a Python library and a FastAPI HTTP service supporting synchronous (`POST /predict`) and asynchronous (`POST /jobs`, `GET /jobs/{id}`) execution.
- **PostgreSQL Persistence & Queueing**: Backed by PostgreSQL (`SQLModel` + `Alembic`) for audit logging, `SKIP LOCKED` + `LISTEN/NOTIFY` async job queueing, schema/config registries, and evaluation/calibration datasets.
- **Content-Addressed Media**: Accept only remote `http(s)://` URIs (fetched with size/timeout limits) or base64/uploaded images—persisted and keyed by SHA-256 content hash with transparent disk caching. No local paths or path traversals are allowed.
- **Jev Compatibility**: Maintain top-level response envelope compatibility with Jev while supporting local Hugging Face (`hf`) extensions.

---

## 2. High-Level Architecture

```mermaid
flowchart LR
    Client["Client Application"] --> ValidatorIn["Request Validator\n(DecisionRequest)"]
    ValidatorIn --> Compiler["Inference Compiler\n(Prompt + Symbol Map)"]
    Compiler --> TokenCheck{"Total Tokens\n<= 8192?"}
    TokenCheck -- No --> Reject["Reject Request\n(No Truncation)"]
    TokenCheck -- Yes --> Model["HF Causal Forward Pass\n(Intern-Decision-4B)"]
    Model --> LogitExtract["Logit Extractor\n(Pos before <decision>)"]
    LogitExtract --> Calib["Candidate Softmax &\nTemp Calibration (T)"]
    Calib --> Assembler["Response Assembler\n(Symbol -> Option Value)"]
    Assembler --> ValidatorOut["Alignment Validator\n(validate_response_against_request)"]
    ValidatorOut --> Client
```

---

## 3. Core Components

### 3.1 Request Validator
- Enforces the `DecisionRequest` schema using strict Pydantic v2 models (`extra="forbid"`, `strict=True`).
- Validates global bounds:
  - `1 <= len(questions) <= 16`
  - `len(images) <= 8` (when provided)
  - `2 <= len(criteria) <= 62` per `choice` or `score` question
- Rejects malformed payloads before any tokenization or GPU work occurs.

### 3.2 Inference Compiler
- Preserves exact insertion order of `questions` and each question's options.
- Maps each question's options to single-token symbols in order: `A–Z`, `a–z`, `0–9` (max 62 symbols).
- Renders:
  1. Verbatim `Intern-Decision` system prompt
  2. Shared `state` (JSON-serialized) and optional `images` (loaded from content-addressed media cache; no local paths)
  3. Decision schema (question instructions and option descriptions, with default `noul` descriptions when omitted)
  4. Complete assistant JSON skeleton containing one `<decision>` placeholder per question field, rendered via `apply_chat_template(..., add_generation_prompt=False, enable_thinking=False, add_vision_id=True)`.
- **Invariant**: No gold answers are inserted into the prompt; `<decision>` is forbidden in user inputs; compilation uses only `state`, `questions`, and optional `images`.
- **Context Gate**: Verifies total rendered tokens (system prompt + state + schema + JSON skeleton + image tokens) are `<= 8192` (`max_length`). Requests exceeding this limit are rejected without truncation.

### 3.3 Forward Pass Engine (HF Backend)
- Executes a single causal forward pass on `Qwen3_5ForConditionalGeneration` with `use_cache=False` and `logits_to_keep=positions` (slicing hidden states before the LM head to avoid materializing `L × V` logits).
- Verifies `<decision>` exists in `tokenizer.get_added_vocab()` and all 62 candidate symbols encode to single tokens.
- Does **not** call `generate()` or perform free-form sampling.
- Ignores `request["model"]` for checkpoint routing; the loaded weights determine execution and are reported in `response["model"]`.

### 3.4 Logit Extractor & Calibration Layer
- For each `<decision>` placeholder, reads the raw logits at the token position **immediately preceding** the placeholder (masked-next-token decision objective).
- Masks logits to only the allowed candidate symbols for that field and computes a softmax.
- Applies post-hoc temperature calibration:
  $$p_{\text{cal}} = \text{softmax}\left(\frac{\log(p)}{T}\right)$$
  with default checkpoint temperature $T = 1.99241824$ (for `Intern-Decision-4B`).

### 3.5 Response Assembler
- Maps calibrated symbol probabilities back to original option values.
- Computes derived fields per question type:
  - `decision`: argmax option value (ties broken lexically).
  - `confidence`: $\max(p_{\text{cal}})$ (modal bucket probability for `score`).
  - `choice`: selected option value (matches `decision`).
  - `noul`: calibrated $P(\text{yes})$.
  - `score`: expected value $\sum_i v_i \cdot p_i$ (plus `legend` echo).
- Populates Jev-compatible envelope (`model`, `answers`, `usage`) and local extensions (`backend="hf"`, `timing`, `calibration`).

### 3.6 Runtime Alignment Validator
- Verifies that `DecisionResponse` matches the originating `DecisionRequest` in field names, field order, question types, option keys, expected-value math, and usage counts (`output_tokens == decision_count == len(questions)`).

---

## 4. Non-Functional Requirements & Benchmarks

### 4.1 Latency Targets (Single RTX 4090, Local HF Path)
End-to-end per-query latency reference baselines:

| Model | Mean | Median / P50 | P95 |
| :--- | ---: | ---: | ---: |
| `Intern-Decision-0.8B` | 33.98 ms | 33.44 ms | 37.50 ms |
| `Intern-Decision-2B` | 33.28 ms | 33.15 ms | 33.55 ms |
| `Intern-Decision-4B` | 44.16 ms | 44.03 ms | 44.60 ms |

### 4.2 Quality & Calibration Baselines (`Intern-Decision-4B`)
- **Benchmark Average**: 90.02 (across Jevbench-Easy/Original/Hard, Typed Decision, ToolACE, AG News, WildJailBreak)
- **Brier Score**: 0.347 (lower is better)
- **ECE**: 0.065 (lower is better)

### 4.3 Hard System Limits
| Constraint | Limit | Enforcement |
| :--- | :--- | :--- |
| Max context length (`max_length`) | 8,192 tokens | Hard reject (no truncation) |
| Questions per request | 1 to 16 | Request validation |
| Options per question | 2 to 62 | Request validation |
| Images per request | 0 to 8 | Request validation |

---

## 5. Related Documents
- [ABI_SPEC.md](file:///home/essobi/DecisionEngine/ABI_SPEC.md) — Formal request/response ABI specification.
- [DATA_MODELS.md](file:///home/essobi/DecisionEngine/DATA_MODELS.md) — Pydantic v2 schemas and runtime alignment validator.
- [ADR.md](file:///home/essobi/DecisionEngine/ADR.md) — Architecture Decision Records.
