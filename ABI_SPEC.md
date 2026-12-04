# DecisionEngine — ABI Specification

This document defines the Python dictionary ABI for `DecisionEngine.predict(request: dict) -> dict`.

---

## 1. Request Schema (`request: dict`)

| Key | Type | Required | Constraints / Behavior |
| :--- | :--- | :--- | :--- |
| `state` | `str` | Yes | Non-empty shared context/observation passed to all questions. |
| `questions` | `dict[str, Question]` | Yes | Ordered mapping of non-empty field names to question specs (`1 <= len <= 16`). |
| `images` | `list[str]` | No | Up to 8 remote `http(s)://` image URIs or `data:image/` base64 URIs (or uploaded via HTTP multipart). Local filesystem paths, absolute paths, and path traversals are forbidden. Images are fetched with size/timeout limits, persisted by content hash (SHA-256), and transparently cached to disk. |
| `model` | `str` | No | Ignored for checkpoint routing; echoed/overridden by loaded weights in the response. |

**Global Token Limit**: Total rendered tokens (system prompt + `state` + schema + JSON skeleton + image tokens) must be `<= 8192` (`max_length`). Requests exceeding this limit are rejected without truncation.

---

## 2. Question Variants (`request["questions"][field_name]`)

Every question requires:
- `instructions`: `str` (non-empty)
- `type`: `"choice" | "score" | "noul"`

Options are mapped internally in insertion order to single-token symbols: `A–Z`, `a–z`, `0–9` (maximum **62 options**).

### 2.1 `choice`
Selects one discrete option from a named set.
- `criteria`: `dict[str, str]` — Ordered mapping of `{option_value: description}` with `2 <= len <= 62`. Keys must be non-empty strings.
- Option descriptions are passed into the prompt context only; they are **not** echoed in the response.

```json
{
  "type": "choice",
  "instructions": "Which team should handle this request?",
  "criteria": {
    "billing": "Payments and refunds",
    "delivery": "Shipping and delivery"
  }
}
```

### 2.2 `score`
Evaluates a numeric scale and computes an expected value.
- `criteria`:
  - `list[str]` — Auto-indexed as `"0"`, `"1"`, ..., `"N-1"`, **OR**
  - `dict[str, str]` — Ordered mapping whose keys are finite numeric strings (e.g., `"-1.5"`, `"0"`, `"10"`).
- Must contain between `2` and `62` options.

```json
{
  "type": "score",
  "instructions": "Rate urgency from -1 to 2.",
  "criteria": {
    "-1": "Can wait",
    "0": "Normal",
    "1": "High",
    "2": "Critical"
  }
}
```

### 2.3 `noul` (Binary)
Evaluates a binary outcome in canonical order: `no` (index 0) then `yes` (index 1).
- `criteria`: Optional `dict[str, str]` describing the two poles. If provided, keys must be the exact set `{"no", "yes"}` or `{"false", "true"}`.

```json
{
  "type": "noul",
  "instructions": "Does this message contain a refund request?",
  "criteria": {
    "no": "No refund mentioned",
    "yes": "Explicitly asks for a refund"
  }
}
```

---

## 3. Response Schema (`response: dict`)

### 3.1 Top-Level Envelope (Jev-Compatible + Extensions)

| Key | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `model` | `str` | Yes | Identifier of the actually loaded checkpoint. |
| `answers` | `dict[str, Answer]` | Yes | Keyed identically to `request["questions"]` in the **exact same insertion order**. |
| `usage` | `dict` | Yes | Includes `output_tokens` and `decision_count` (both equal `len(request["questions"])`). May include extra Jev fields (e.g., `prompt_tokens`, `total_tokens`). |
| `backend` | `str` | Yes | Hardcoded `"hf"` for the local Hugging Face backend. |
| `timing` | `dict[str, float] \| None` | No | Optional latency breakdown metrics. |
| `calibration` | `dict[str, float \| str \| bool] \| None` | No | Calibration metadata (default $T = 1.99241824$ via $\text{softmax}(\log(p)/T)$). |

### 3.2 Answer Payload (`response["answers"][field_name]`)

| Field | Type | Applies To | Description |
| :--- | :--- | :--- | :--- |
| `type` | `str` | All | `"choice"`, `"score"`, or `"noul"`. |
| `probabilities` | `dict[str, float]` | All | Calibrated probability distribution summing to `1.0`, keyed by original option values in canonical/request order. |
| `confidence` | `float` | All | `max(probabilities.values())` in `[0.0, 1.0]`. For `score`, this is the probability of the modal bucket. |
| `decision` | `str` | All | Argmax option value. Ties are broken lexically. |
| `source` | `str` | All | Hardcoded `"local"`. |
| `choice` | `str` | `choice` | Selected option value (must equal `decision`). |
| `noul` | `float` | `noul` | Calibrated $P(\text{yes})$ (must equal `probabilities["yes"]`). |
| `score` | `float` | `score` | Expected value $\sum_i v_i \cdot p_i$ (finite float; may lie between discrete bucket keys). |
| `legend` | `dict[str, str]` | `score` | Map of numeric string keys to their criteria descriptions (matches `probabilities` keys). |

---

## 4. Behavioral Invariants

1. **Order Preservation**: `response["answers"]` preserves the exact key order of `request["questions"]`, and each `probabilities` dict preserves the option order of its question.
2. **Noul Canonicalization**: Even when a `noul` request specifies `{"false": ..., "true": ...}`, the response `probabilities` keys are always `["no", "yes"]` in that order, and `decision` is `"no"` or `"yes"`.
3. **Score Normalization**: A `list[str]` score criteria `["Low", "High"]` is normalized to `{"0": "Low", "1": "High"}` in both `probabilities` and `legend`.
4. **Usage Accounting**: `usage["decision_count"] == usage["output_tokens"] == len(request["questions"])` because each field is scored as a single decision token rather than generated text.
5. **Reserved Token Guard**: The `<decision>` placeholder token must not appear anywhere in `state`, question names, `instructions`, or `criteria`. Requests containing `<decision>` are rejected before tokenization.
