# How to Write DecisionEngine Pipelines (`.de` DSL)

A `.de` file describes a **deterministic decision pipeline** in plain, indented text. Every pipeline compiles to a validated DAG (`DecisionGraphSpec`) that runs on GPU (`decide`) and CPU (`extract`, `tool`, `review`, `stop`).

---

## 1. Pipeline Header

Start every file with `pipeline <name>:` (optional `v<N>` version):

```de
pipeline soc_ip_triage v1:
```

*(Alias: `graph <name>:` is also accepted.)*

---

## 2. The 5 Primitives

### 1) `extract` — Pull structured values out of `state`
Built-in kinds: `ipv4`, `email`, `url`, `regex "<pattern>"`, `path "<dot.path>"`.

```de
  extract ip as ipv4
  extract actor as email
```

Multi-field block:
```de
  extract:
    ip as ipv4
    domain as regex "https?://([^/]+)"
```

Values are stored at `extracted.<name>` (e.g., `extracted.ip`).

**What `extract` scans:** If `state` is a string, `extract` scans it directly; if `state` is a JSON object, `extract` scans its JSON serialization (for `ipv4`/`email`/`url`/`regex`) or resolves dot-paths directly (for `jsonpath`).

---

### 2) `decide` — Single-pass calibrated GPU decision
Three question types:
- **`binary`** (`yes` / `no`, optional descriptions)
- **`choice`** (named options with criteria)
- **`score`** (ordered 0..N rubric)

```de
  decide triage:
    binary is_suspicious "Is this login suspicious?"
    choice severity "How severe is the incident?":
      low: "Routine noise"
      medium: "Needs follow-up"
      high: "Active compromise"
    score confidence_level "Evidence strength (0-2)":
      0: "Weak"
      1: "Moderate"
      2: "Strong"
```

Results are stored at:
- `decisions.<node_id>.<field>.decision` (winning label — always a string, including `"0"`, `"1"`, `"2"` for `score`)
- `decisions.<node_id>.<field>.probabilities.<label>` (calibrated discrete probability per label; string keys `"0"`, `"1"`, `"2"` for `score`)

**What `decide` sees:** On the first node, `decide` receives raw `state`. Once any earlier `extract`, `decide`, or `tool` node has run, downstream `decide` nodes automatically receive an enriched context object containing `{input, extracted, prior_decisions, tool_outputs}`.

---

### 3) `tool` — Call a code-defined `@tool`
Static tool name (`"ip_reputation"`) or dynamic tool chosen by a prior decision (`decisions.triage.action.decision`):

```de
  tool enrich using "ip_reputation"
    retry 1
    on_error continue
    when decisions.triage.is_suspicious.decision == "yes":
    ip = extracted.ip
```

Single tool outputs are stored at `tool_outputs.<node_id>` (e.g., reference `tool_outputs.enrich.risk_score >= 0.8` in downstream `when` guards).

**Dynamic tool selection (no quotes):**
```de
  tool run using decisions.triage.action.decision:
    ip = extracted.ip
```

**Fan-out over a list (`foreach`):**
Binds `item` for each element in the list and stores a list of outputs at `tool_outputs.<node_id>`:

```de
  tool scan using "ip_reputation" foreach state.ips retry 1 on_error continue:
    ip = item
```

Options:
- `foreach <path>` — iterate over a list in `state.*`, `extracted.*`, or `tool_outputs.*`
- `retry <0..5>` — retry failed tool calls up to N times
- `on_error fail | continue` — fail the pipeline (default) or record `{"error": ..., "skipped": true}` and continue

---

### 4) `review` — Human-in-the-Loop (HITL) escalation
Escalate borderline or high-stakes decisions to a named review queue. `review` is **non-blocking**: it records an escalation entry in `trace.reviews` (persisted to the Review Queue) and allows subsequent nodes to run unless followed by a `stop`.

```de
  review soc_review "Low confidence or high severity"
    queue soc
    when decisions.triage.is_suspicious.decision == "yes" and decisions.triage.is_suspicious.probabilities.yes < 0.85
    or decisions.triage.severity.decision == "high"
```

---

### 5) `stop` — Explicit filter / early exit
Short-circuit the pipeline immediately with a reason:

```de
  stop allow_clean "Benign traffic" when decisions.triage.is_suspicious.decision == "no"
```

---

## 3. Context Namespaces & Guards

| Namespace | Populated by | Example |
|---|---|---|
| `state.*` | Caller's input payload | `state.ips` |
| `extracted.*` | `extract` nodes | `extracted.ip` |
| `decisions.*` | `decide` nodes | `decisions.triage.is_suspicious.probabilities.yes` |
| `tool_outputs.*` | `tool` nodes | `tool_outputs.enrich.risk_score` |

Attach a guard to `decide`, `tool`, `review`, or `stop`:

- **Operators:** `==`, `!=`, `<`, `<=`, `>`, `>=`, `exists`, `in`
  - `exists` is postfix: `when extracted.ip exists`
  - `in` takes a JSON list literal: `when decisions.triage.severity.decision in ["medium", "high"]`
- **AND / OR:** `and` binds tighter than `or` (`when a == "yes" and b < 0.85 or c == "high"`). Parentheses and `not` are not currently supported—use `!=` or split into separate `or` clauses.
- **ELSE:** `else` attaches to the preceding branching node and runs if its guarded sibling did **not** match. Keep `else` immediately after its guarded sibling.
- **Multi-line headers:** `when`, `and`, `or`, `foreach`, `retry`, `on_error`, `queue`, and `else` may be wrapped onto indented continuation lines for readability.

---

## 4. Complete Example

```de
pipeline soc_login_guard v1:
  extract ip as ipv4

  decide initial_triage:
    binary is_suspicious "Does this login look suspicious?"

  stop allow_clean "Low-risk login" when decisions.initial_triage.is_suspicious.decision == "no"

  tool intel using "ip_reputation" retry 1 on_error continue:
    ip = extracted.ip

  decide final_verdict:
    binary block_session "Should we immediately terminate and block this session?"

  review escalate_soc "Confirm session block"
    queue soc
    when decisions.final_verdict.block_session.decision == "yes"
    and decisions.final_verdict.block_session.probabilities.yes < 0.85
```

---

## 5. Running & Testing a `.de` File

- **Workbench UI:** Open **Pipelines → Import from `.de` DSL**, paste, and click **Compile `.de` → Pipeline**.
- **REST API:** `POST /pipelines/compile-dsl` with `{"dsl": "..."}`.
- **CLI:** `de run my_pipeline.de --state '{"text": "..."}'` or `de diagram my_pipeline.de`.
