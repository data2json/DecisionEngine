"""Decision Cascade Graphs: deterministic extract -> decision -> tool DAG execution."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from collections.abc import Callable
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from decision_engine.errors import DecisionEngineError
from decision_engine.models import DecisionRequest, QuestionSpec

MAX_GRAPH_NODES = 16
MAX_GRAPH_DEPTH = 8

BUILTIN_PATTERNS: dict[str, re.Pattern[str]] = {
    "ipv4": re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "url": re.compile(r"https?://[^\s\"'<>]+"),
}


class PredictorProtocol(Protocol):
    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]: ...


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Node & Edge Specifications
# ---------------------------------------------------------------------------


class ExtractorSpec(_StrictModel):
    """Extract a structured value from state into context.extracted[target]."""

    target: str = Field(..., min_length=1)
    kind: Literal["ipv4", "email", "url", "regex", "path"] = "regex"
    pattern: str | None = Field(
        default=None,
        description="Regex pattern (for kind='regex') or dot-path into dict state (for kind='path').",
    )
    all_matches: bool = False


class ExtractNode(_StrictModel):
    id: str = Field(..., min_length=1)
    type: Literal["extract"] = "extract"
    extractors: list[ExtractorSpec] = Field(..., min_length=1)


class DecisionNode(_StrictModel):
    id: str = Field(..., min_length=1)
    type: Literal["decision"] = "decision"
    questions: dict[str, QuestionSpec] = Field(..., min_length=1, max_length=16)


class ToolNode(_StrictModel):
    id: str = Field(..., min_length=1)
    type: Literal["tool"] = "tool"
    tool: str | None = Field(
        default=None,
        description="Static registered tool name.",
    )
    tool_from: str | None = Field(
        default=None,
        description="Dot-path to a model decision that picks the tool name (e.g. 'decisions.triage.tool.decision').",
    )
    params: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping of tool argument name -> dot-path into context (e.g. 'extracted.ip').",
    )
    foreach: str | None = Field(
        default=None,
        description="Optional dot-path to a list in context to iterate over (binds 'item' per call).",
    )
    retries: int = Field(default=0, ge=0, le=5)
    on_error: Literal["fail", "continue"] = "fail"

    @model_validator(mode="after")
    def validate_tool_source(self) -> ToolNode:
        if bool(self.tool) == bool(self.tool_from):
            raise ValueError("ToolNode must specify exactly one of 'tool' or 'tool_from'")
        return self


class ReviewNode(_StrictModel):
    id: str = Field(..., min_length=1)
    type: Literal["review"] = "review"
    queue: str = Field(default="default", min_length=1)
    reason: str | None = None


class StopNode(_StrictModel):
    id: str = Field(..., min_length=1)
    type: Literal["stop"] = "stop"
    reason: str = Field(default="stopped", min_length=1)
    outcome: str | None = None


GraphNode = Annotated[
    ExtractNode | DecisionNode | ToolNode | ReviewNode | StopNode,
    Field(discriminator="type"),
]


class EdgeCondition(_StrictModel):
    path: str = Field(..., min_length=1)
    op: Literal["==", "!=", "<", "<=", ">", ">=", "exists", "in"]
    value: Any = None


class EdgeSpec(_StrictModel):
    source: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1)
    when: list[EdgeCondition] = Field(default_factory=list)
    when_any: list[list[EdgeCondition]] = Field(default_factory=list)
    is_else: bool = False


class DecisionGraphSpec(_StrictModel):
    name: str = Field(..., min_length=1)
    version: int = Field(default=1, ge=1)
    description: str | None = None
    demo_state: Any | None = None
    entry: str = Field(..., min_length=1)
    nodes: list[GraphNode] = Field(..., min_length=1, max_length=MAX_GRAPH_NODES)
    edges: list[EdgeSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_dag(self) -> DecisionGraphSpec:
        node_ids = [n.id for n in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("Graph node IDs must be unique")
        id_set = set(node_ids)
        if self.entry not in id_set:
            raise ValueError(f"Entry node {self.entry!r} not found in nodes")

        adj: dict[str, list[str]] = {nid: [] for nid in id_set}
        indeg: dict[str, int] = dict.fromkeys(id_set, 0)
        for edge in self.edges:
            if edge.source not in id_set or edge.target not in id_set:
                raise ValueError(f"Edge {edge.source!r} -> {edge.target!r} references unknown node")
            adj[edge.source].append(edge.target)
            indeg[edge.target] += 1

        # Kahn's algorithm for cycle detection + longest path depth check
        q: deque[str] = deque(nid for nid, d in indeg.items() if d == 0)
        visited = 0
        depth: dict[str, int] = dict.fromkeys(id_set, 1)
        while q:
            curr = q.popleft()
            visited += 1
            for nxt in adj[curr]:
                depth[nxt] = max(depth[nxt], depth[curr] + 1)
                if depth[nxt] > MAX_GRAPH_DEPTH:
                    raise ValueError(f"Graph exceeds max depth of {MAX_GRAPH_DEPTH}")
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    q.append(nxt)

        if visited != len(id_set):
            raise ValueError("DecisionGraphSpec must be acyclic (cycle detected)")
        return self


# ---------------------------------------------------------------------------
# Tool Registry (Allowlisted Programmatic Tools)
# ---------------------------------------------------------------------------


ToolCallable = Callable[..., dict[str, Any]]


class ToolRegistry:
    """Allowlist of programmatic tools callable from ToolNode."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolCallable] = {}

    def register(self, name: str, fn: ToolCallable) -> None:
        if not name.strip():
            raise ValueError("Tool name must be non-empty")
        self._tools[name] = fn

    def list_tools(self) -> list[str]:
        return sorted(self._tools.keys())

    def invoke(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        fn = self._tools.get(name)
        if fn is None:
            raise DecisionEngineError(f"Tool {name!r} is not in the allowlisted ToolRegistry")
        result = fn(**params)
        if not isinstance(result, dict):
            return {"result": result}
        return result


# ---------------------------------------------------------------------------
# Path Resolution, Extraction, Predicate Evaluation & Execution
# ---------------------------------------------------------------------------


def resolve_path(context: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Resolve a dot-separated path into a nested dict; returns (found, value)."""
    curr: Any = context
    for part in path.split("."):
        if isinstance(curr, dict) and part in curr:
            curr = curr[part]
        else:
            return False, None
    return True, curr


def evaluate_condition(context: dict[str, Any], cond: EdgeCondition) -> bool:
    found, val = resolve_path(context, cond.path)
    if cond.op == "exists":
        expected = True if cond.value is None else bool(cond.value)
        return (found and val is not None) is expected
    if not found:
        return False
    if cond.op == "==":
        return val == cond.value
    if cond.op == "!=":
        return val != cond.value
    if cond.op == "in":
        return isinstance(cond.value, (list, tuple, set)) and val in cond.value
    try:
        a = float(val)
        b = float(cond.value)
    except (TypeError, ValueError):
        return False
    if cond.op == "<":
        return a < b
    if cond.op == "<=":
        return a <= b
    if cond.op == ">":
        return a > b
    if cond.op == ">=":
        return a >= b
    return False


def _run_extract_node(node: ExtractNode, state: str | dict[str, Any]) -> dict[str, Any]:
    state_text = state if isinstance(state, str) else json.dumps(state, ensure_ascii=False)
    extracted: dict[str, Any] = {}
    for spec in node.extractors:
        if spec.kind == "path":
            if isinstance(state, dict) and spec.pattern:
                found, val = resolve_path(state, spec.pattern)
                if found:
                    extracted[spec.target] = val
            continue
        pattern = (
            re.compile(spec.pattern)
            if spec.kind == "regex" and spec.pattern
            else BUILTIN_PATTERNS.get(spec.kind)
        )
        if pattern is None:
            continue
        if spec.all_matches:
            matches = pattern.findall(state_text)
            if matches:
                extracted[spec.target] = matches
        else:
            m = pattern.search(state_text)
            if m:
                extracted[spec.target] = m.group(1) if m.lastindex else m.group(0)
    return extracted


class NodeExecutionRecord(BaseModel):
    node_id: str
    node_type: str
    elapsed_ms: float
    output: Any


class GraphRunTrace(BaseModel):
    graph_name: str
    graph_version: int
    total_ms: float
    extracted: dict[str, Any]
    decisions: dict[str, Any]
    tool_outputs: dict[str, Any]
    reviews: list[dict[str, Any]] = Field(default_factory=list)
    stopped_reason: str | None = None
    steps: list[NodeExecutionRecord]


class GraphRunner:
    """Executes a validated DecisionGraphSpec against a Predictor and ToolRegistry."""

    def __init__(
        self,
        predictor: PredictorProtocol,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        self.predictor = predictor
        self.tool_registry = tool_registry or ToolRegistry()

    def run(
        self,
        graph: DecisionGraphSpec,
        state: str | dict[str, Any],
        *,
        images: list[str] | None = None,
        recorded_tool_outputs: dict[str, dict[str, Any]] | None = None,
    ) -> GraphRunTrace:
        t_start = time.perf_counter()
        nodes_by_id = {n.id: n for n in graph.nodes}
        outgoing: dict[str, list[EdgeSpec]] = {n.id: [] for n in graph.nodes}
        for edge in graph.edges:
            outgoing[edge.source].append(edge)

        context: dict[str, Any] = {
            "state": state,
            "extracted": {},
            "decisions": {},
            "tool_outputs": {},
        }
        steps: list[NodeExecutionRecord] = []
        reviews: list[dict[str, Any]] = []
        stopped_reason: str | None = None
        queue: deque[str] = deque([graph.entry])
        executed: set[str] = set()

        while queue:
            nid = queue.popleft()
            if nid in executed:
                continue
            executed.add(nid)
            node = nodes_by_id[nid]
            t0 = time.perf_counter()

            if isinstance(node, ExtractNode):
                out = _run_extract_node(node, state)
                context["extracted"].update(out)
            elif isinstance(node, DecisionNode):
                enriched_state: str | dict[str, Any] = state
                if context["extracted"] or context["decisions"] or context["tool_outputs"]:
                    enriched_state = {
                        "input": state,
                        "extracted": context["extracted"],
                        "prior_decisions": {
                            k: {f: a.get("decision") for f, a in v.items()}
                            for k, v in context["decisions"].items()
                        },
                        "tool_outputs": context["tool_outputs"],
                    }
                req = DecisionRequest(
                    state=enriched_state,
                    questions=node.questions,
                    images=images,
                )
                resp = self.predictor.predict(req)
                out = resp.get("answers", {})
                context["decisions"][node.id] = out
            elif isinstance(node, ToolNode):
                if recorded_tool_outputs is not None and node.id in recorded_tool_outputs:
                    out = recorded_tool_outputs[node.id]
                    context["tool_outputs"][node.id] = out
                else:
                    if node.tool:
                        tool_name = node.tool
                    else:
                        assert node.tool_from is not None
                        found, picked = resolve_path(context, node.tool_from)
                        if not found or not isinstance(picked, str):
                            raise DecisionEngineError(
                                f"ToolNode {node.id!r} could not resolve tool name from {node.tool_from!r}"
                            )
                        tool_name = picked

                    def _invoke_with_policy(
                        t_name: str,
                        call_ctx: dict[str, Any],
                        node_ref: ToolNode = node,
                    ) -> Any:
                        bound_params: dict[str, Any] = {}
                        for arg_name, src_path in node_ref.params.items():
                            found, val = resolve_path(call_ctx, src_path)
                            if not found:
                                raise DecisionEngineError(
                                    f"ToolNode {node_ref.id!r} missing required param {arg_name!r} at {src_path!r}"
                                )
                            bound_params[arg_name] = val
                        last_exc: Exception | None = None
                        for _ in range(node_ref.retries + 1):
                            try:
                                return self.tool_registry.invoke(t_name, bound_params)
                            except Exception as exc:
                                last_exc = exc
                        if node_ref.on_error == "continue":
                            return {"error": str(last_exc), "skipped": True}
                        assert last_exc is not None
                        raise last_exc

                    if node.foreach:
                        found_list, items = resolve_path(context, node.foreach)
                        if not found_list or not isinstance(items, list):
                            items = []
                        out = [
                            _invoke_with_policy(tool_name, {**context, "item": it})
                            for it in items
                        ]
                    else:
                        out = _invoke_with_policy(tool_name, context)
                    context["tool_outputs"][node.id] = out
            elif isinstance(node, ReviewNode):
                out = {
                    "queue": node.queue,
                    "reason": node.reason or f"Escalated by node {node.id}",
                }
                reviews.append({"node_id": node.id, **out})
            elif isinstance(node, StopNode):
                out = {"reason": node.reason, "outcome": node.outcome}
                stopped_reason = node.reason
                steps.append(
                    NodeExecutionRecord(
                        node_id=node.id,
                        node_type=node.type,
                        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                        output=out,
                    )
                )
                break
            else:
                raise DecisionEngineError(f"Unsupported node type: {type(node).__name__}")

            steps.append(
                NodeExecutionRecord(
                    node_id=node.id,
                    node_type=node.type,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    output=out,
                )
            )

            non_else = [e for e in outgoing[nid] if not e.is_else]
            else_edges = [e for e in outgoing[nid] if e.is_else]
            matched_any = False
            for edge in non_else:
                cond_ok = (
                    any(all(evaluate_condition(context, c) for c in grp) for grp in edge.when_any)
                    if edge.when_any
                    else all(evaluate_condition(context, c) for c in edge.when)
                )
                if cond_ok:
                    matched_any = True
                    if edge.target not in executed:
                        queue.append(edge.target)
            if not matched_any:
                for edge in else_edges:
                    if edge.target not in executed:
                        queue.append(edge.target)

        return GraphRunTrace(
            graph_name=graph.name,
            graph_version=graph.version,
            total_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
            extracted=context["extracted"],
            decisions=context["decisions"],
            tool_outputs=context["tool_outputs"],
            reviews=reviews,
            stopped_reason=stopped_reason,
            steps=steps,
        )


def to_mermaid(graph: DecisionGraphSpec, trace: GraphRunTrace | None = None) -> str:
    """Project a DecisionGraphSpec (and optional GraphRunTrace) to a Mermaid flowchart."""
    step_by_id = {s.node_id: s for s in trace.steps} if trace is not None else {}
    lines: list[str] = ["flowchart TD"]

    for node in graph.nodes:
        step = step_by_id.get(node.id)
        if isinstance(node, ExtractNode):
            fields = ", ".join(f"{e.target} ({e.kind})" for e in node.extractors)
            label = f"extract: {fields}"
            if step is not None:
                label += f" [{step.elapsed_ms:.1f}ms]"
            lines.append(f'  {node.id}["{label}"]')
        elif isinstance(node, ToolNode):
            tname = node.tool or f"from {node.tool_from}"
            label = f"tool: {tname}"
            if step is not None:
                label += f" [{step.elapsed_ms:.1f}ms]"
            lines.append(f'  {node.id}("{label}")')
        elif isinstance(node, DecisionNode):
            qnames = ", ".join(node.questions.keys())
            label = f"decide: {node.id} ({qnames})"
            if step is not None:
                summary = ", ".join(
                    f"{k}={v.get('decision')} ({v.get('confidence', 0):.2f})"
                    for k, v in step.output.items()
                )
                label += f" | {summary} [{step.elapsed_ms:.1f}ms]"
            lines.append(f'  {node.id}{{"{label}"}}')

    for edge in graph.edges:
        if edge.when:
            cond_txt = " & ".join(
                f"{c.path} exists" if c.op == "exists" else f"{c.path} {c.op} {c.value}"
                for c in edge.when
            ).replace('"', "'")
            lines.append(f'  {edge.source} -->|"{cond_txt}"| {edge.target}')
        else:
            lines.append(f"  {edge.source} --> {edge.target}")

    if step_by_id:
        lines.append("  classDef executed fill:#1e1b4b,stroke:#6366f1,color:#e0e7ff,stroke-width:2px;")
        lines.append(f"  class {','.join(step_by_id.keys())} executed;")

    return "\n".join(lines)
