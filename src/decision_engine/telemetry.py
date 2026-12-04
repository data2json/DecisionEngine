"""Optional OpenTelemetry tracing and shadow-routing drift metrics."""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

try:
    from opentelemetry import trace as _otel_trace  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional dependency
    _otel_trace = None


class _NoOpSpan:
    def set_attribute(self, key: str, value: Any) -> None:
        return None


@contextmanager
def start_span(name: str, attributes: dict[str, Any] | None = None) -> Iterator[Any]:
    """Start an OpenTelemetry span if `opentelemetry` is installed, else no-op."""
    if _otel_trace is None:
        yield _NoOpSpan()
        return
    tracer = _otel_trace.get_tracer("decision_engine")
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for k, v in attributes.items():
                span.set_attribute(k, v)
        yield span


def kl_divergence(p: dict[str, float], q: dict[str, float], eps: float = 1e-9) -> float:
    """Compute D_KL(P || Q) in nats over the union of label keys."""
    keys = set(p.keys()) | set(q.keys())
    if not keys:
        return 0.0
    total = 0.0
    for k in keys:
        pk = max(float(p.get(k, 0.0)), eps)
        qk = max(float(q.get(k, 0.0)), eps)
        total += pk * math.log(pk / qk)
    return max(0.0, total)


def compare_decision_maps(
    active_decisions: dict[str, Any],
    shadow_decisions: dict[str, Any],
) -> dict[str, Any]:
    """Compare two pipeline decision maps and compute agreement rate and mean KL."""
    shared_nodes = sorted(set(active_decisions.keys()) & set(shadow_decisions.keys()))
    total_fields = 0
    agreed_fields = 0
    kl_values: list[float] = []
    diffs: list[dict[str, Any]] = []

    for node_id in shared_nodes:
        a_node = active_decisions.get(node_id) or {}
        s_node = shadow_decisions.get(node_id) or {}
        a_dec = a_node.get("decisions", {}) if isinstance(a_node, dict) else {}
        s_dec = s_node.get("decisions", {}) if isinstance(s_node, dict) else {}
        a_probs = a_node.get("probabilities", {}) if isinstance(a_node, dict) else {}
        s_probs = s_node.get("probabilities", {}) if isinstance(s_node, dict) else {}
        for field in sorted(set(a_dec.keys()) & set(s_dec.keys())):
            total_fields += 1
            if a_dec[field] == s_dec[field]:
                agreed_fields += 1
            else:
                diffs.append(
                    {
                        "node_id": node_id,
                        "field": field,
                        "active": a_dec[field],
                        "shadow": s_dec[field],
                    }
                )
            if isinstance(a_probs.get(field), dict) and isinstance(s_probs.get(field), dict):
                kl_values.append(kl_divergence(a_probs[field], s_probs[field]))

    return {
        "compared_fields": total_fields,
        "agreed_fields": agreed_fields,
        "agreement_rate": (agreed_fields / total_fields) if total_fields else 1.0,
        "mean_kl_divergence": (sum(kl_values) / len(kl_values)) if kl_values else 0.0,
        "diffs": diffs,
    }
