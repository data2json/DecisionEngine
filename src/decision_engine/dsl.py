"""Compiler from the DecisionEngine .de DSL to validated DecisionGraphSpec."""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from decision_engine.graph import DecisionGraphSpec, EdgeCondition
from decision_engine.models import ChoiceQuestion, NoulQuestion, QuestionSpec, ScoreQuestion
from decision_engine.tools import RegisteredTool


class DslSyntaxError(ValueError):
    """Raised when a .de file cannot be parsed."""


def _parse_value(raw: str) -> Any:
    s = raw.strip()
    if s in ("true", "True"):
        return True
    if s in ("false", "False"):
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        return json.loads(s)
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def _parse_conditions(expr: str, line_no: int) -> list[dict[str, Any]]:
    conds: list[dict[str, Any]] = []
    for clause in re.split(r"\s+and\s+", expr.strip()):
        c = clause.strip()
        if not c:
            continue
        m_exists = re.match(r"^([A-Za-z0-9_.-]+)\s+exists$", c)
        if m_exists:
            conds.append({"path": m_exists.group(1), "op": "exists", "value": True})
            continue
        m_cmp = re.match(r"^([A-Za-z0-9_.-]+)\s*(==|!=|<=|>=|<|>|in)\s*(.+)$", c)
        if not m_cmp:
            raise DslSyntaxError(f"Line {line_no}: invalid condition {c!r}")
        conds.append(
            {
                "path": m_cmp.group(1),
                "op": m_cmp.group(2),
                "value": _parse_value(m_cmp.group(3)),
            }
        )
    return conds


def _parse_extractor_line(text: str, line_no: int) -> dict[str, Any]:
    m = re.match(r"^([A-Za-z0-9_-]+)\s+as\s+(ipv4|email|url|regex|path)(?:\s+\"([^\"]+)\")?$", text)
    if not m:
        raise DslSyntaxError(f"Line {line_no}: invalid extractor {text!r}")
    spec: dict[str, Any] = {"target": m.group(1), "kind": m.group(2)}
    if m.group(3) is not None:
        spec["pattern"] = m.group(3)
    return spec


def compile_dsl(source: str) -> DecisionGraphSpec:
    """Compile .de DSL text into a validated DecisionGraphSpec."""
    raw_lines: list[tuple[int, int, str]] = []
    for idx, line in enumerate(source.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        raw_lines.append((idx, indent, stripped))

    if not raw_lines:
        raise DslSyntaxError("Empty .de file")

    # Join multi-line headers (e.g. `when`, `and`, `or`, `foreach`, `retry`, `on_error`, `queue`, `else`)
    _CONT_PREFIXES = ("when ", "and ", "or ", "foreach ", "retry ", "on_error ", "queue ")
    lines: list[tuple[int, int, str]] = []
    for line_no, indent, text in raw_lines:
        is_cont = text.startswith(_CONT_PREFIXES) or text == "else"
        if lines and is_cont and not lines[-1][2].endswith(":"):
            prev_no, prev_ind, prev_txt = lines[-1]
            lines[-1] = (prev_no, prev_ind, f"{prev_txt} {text}")
        else:
            lines.append((line_no, indent, text))

    first_no, _, first_txt = lines[0]
    m_hdr = re.match(r"^(?:graph|pipeline)\s+([A-Za-z0-9_-]+)(?:\s+v(\d+))?:$", first_txt)
    if not m_hdr:
        raise DslSyntaxError(f"Line {first_no}: expected 'graph <name> [vN]:'")
    graph_name = m_hdr.group(1)
    graph_version = int(m_hdr.group(2) or 1)

    nodes: list[dict[str, Any]] = []
    node_when: dict[str, list[dict[str, Any]]] = {}
    node_when_any: dict[str, list[list[dict[str, Any]]]] = {}
    node_is_else: set[str] = set()
    i = 1
    extract_counter = 0

    def _record_guard(target_id: str, guard_expr: str | None, line_no: int) -> None:
        if not guard_expr:
            return
        g = guard_expr.strip()
        if g == "else":
            node_is_else.add(target_id)
            return
        if " or " in g:
            groups = [_parse_conditions(part.strip(), line_no) for part in g.split(" or ") if part.strip()]
            node_when_any[target_id] = groups
        else:
            node_when[target_id] = _parse_conditions(g, line_no)

    while i < len(lines):
        line_no, indent, text = lines[i]
        if text.startswith("extract "):
            extract_counter += 1
            nid = f"extract_{extract_counter}"
            spec = _parse_extractor_line(text[len("extract ") :].strip(), line_no)
            nodes.append({"id": nid, "type": "extract", "extractors": [spec]})
            i += 1
            continue

        if text == "extract:":
            extract_counter += 1
            nid = f"extract_{extract_counter}"
            extractors: list[dict[str, Any]] = []
            i += 1
            while i < len(lines) and lines[i][1] > indent:
                extractors.append(_parse_extractor_line(lines[i][2], lines[i][0]))
                i += 1
            nodes.append({"id": nid, "type": "extract", "extractors": extractors})
            continue

        if text.startswith("decide "):
            m_dec = re.match(r"^decide\s+([A-Za-z0-9_-]+)(?:\s+(?:when\s+(.+)|(else)))?:$", text)
            if not m_dec:
                raise DslSyntaxError(f"Line {line_no}: invalid decide header {text!r}")
            nid = m_dec.group(1)
            _record_guard(nid, m_dec.group(2) or m_dec.group(3), line_no)
            questions: dict[str, Any] = {}
            i += 1
            while i < len(lines) and lines[i][1] > indent:
                q_no, q_ind, q_txt = lines[i]
                m_q = re.match(r"^(binary|noul|choice|score)\s+([A-Za-z0-9_-]+)\s+\"([^\"]+)\":?$", q_txt)
                if not m_q:
                    raise DslSyntaxError(f"Line {q_no}: invalid question {q_txt!r}")
                raw_type, q_name, q_instr = m_q.group(1), m_q.group(2), m_q.group(3)
                q_type = "noul" if raw_type == "binary" else raw_type
                i += 1
                sub_items: list[tuple[str, str]] = []
                while i < len(lines) and lines[i][1] > q_ind:
                    s_no, _, s_txt = lines[i]
                    m_opt = re.match(r"^([A-Za-z0-9_-]+):\s*\"([^\"]+)\"$", s_txt)
                    if not m_opt:
                        raise DslSyntaxError(f"Line {s_no}: invalid option {s_txt!r}")
                    sub_items.append((m_opt.group(1), m_opt.group(2)))
                    i += 1
                if q_type == "noul":
                    q_spec: dict[str, Any] = {"type": "noul", "instructions": q_instr}
                    if sub_items:
                        q_spec["criteria"] = dict(sub_items)
                elif q_type == "score":
                    q_spec = {
                        "type": "score",
                        "instructions": q_instr,
                        "criteria": [desc for _, desc in sub_items],
                    }
                else:
                    q_spec = {
                        "type": "choice",
                        "instructions": q_instr,
                        "criteria": dict(sub_items),
                    }
                questions[q_name] = q_spec
            nodes.append({"id": nid, "type": "decision", "questions": questions})
            continue

        if text.startswith("tool "):
            m_tool = re.match(
                r"^tool\s+([A-Za-z0-9_-]+)\s+using\s+(.+?)"
                r"(?:\s+foreach\s+([A-Za-z0-9_.-]+))?"
                r"(?:\s+retry\s+(\d+))?"
                r"(?:\s+on_error\s+(fail|continue))?"
                r"(?:\s+(?:when\s+(.+)|(else)))?:$",
                text,
            )
            if not m_tool:
                raise DslSyntaxError(f"Line {line_no}: invalid tool header {text!r}")
            nid = m_tool.group(1)
            using_raw = m_tool.group(2).strip()
            foreach_path = m_tool.group(3)
            retries_val = int(m_tool.group(4)) if m_tool.group(4) else 0
            on_error_val = m_tool.group(5) or "fail"
            _record_guard(nid, m_tool.group(6) or m_tool.group(7), line_no)
            params: dict[str, str] = {}
            i += 1
            while i < len(lines) and lines[i][1] > indent:
                p_no, _, p_txt = lines[i]
                m_p = re.match(r"^([A-Za-z0-9_-]+)\s*=\s*([A-Za-z0-9_.-]+)$", p_txt)
                if not m_p:
                    raise DslSyntaxError(f"Line {p_no}: invalid tool param {p_txt!r}")
                params[m_p.group(1)] = m_p.group(2)
                i += 1
            node_dict: dict[str, Any] = {
                "id": nid,
                "type": "tool",
                "params": params,
                "retries": retries_val,
                "on_error": on_error_val,
            }
            if foreach_path:
                node_dict["foreach"] = foreach_path
            if using_raw.startswith('"') and using_raw.endswith('"'):
                node_dict["tool"] = using_raw[1:-1]
            else:
                node_dict["tool_from"] = using_raw
            nodes.append(node_dict)
            continue

        if text.startswith("review "):
            m_rev = re.match(
                r'^review\s+([A-Za-z0-9_-]+)\s+"([^"]+)"(?:\s+queue\s+([A-Za-z0-9_-]+))?(?:\s+(?:when\s+(.+)|(else)))?$',
                text,
            )
            if not m_rev:
                raise DslSyntaxError(f"Line {line_no}: invalid review statement {text!r}")
            nid = m_rev.group(1)
            _record_guard(nid, m_rev.group(4) or m_rev.group(5), line_no)
            nodes.append(
                {
                    "id": nid,
                    "type": "review",
                    "reason": m_rev.group(2),
                    "queue": m_rev.group(3) or "default",
                }
            )
            i += 1
            continue

        if text.startswith("stop "):
            m_stop = re.match(
                r'^stop\s+([A-Za-z0-9_-]+)\s+"([^"]+)"(?:\s+(?:when\s+(.+)|(else)))?$',
                text,
            )
            if not m_stop:
                raise DslSyntaxError(f"Line {line_no}: invalid stop statement {text!r}")
            nid = m_stop.group(1)
            _record_guard(nid, m_stop.group(3) or m_stop.group(4), line_no)
            nodes.append({"id": nid, "type": "stop", "reason": m_stop.group(2)})
            i += 1
            continue

        raise DslSyntaxError(f"Line {line_no}: unexpected statement {text!r}")

    if not nodes:
        raise DslSyntaxError("Graph must contain at least one node")

    edges: list[dict[str, Any]] = []
    for idx in range(len(nodes) - 1):
        src_node = nodes[idx]
        src_id = src_node["id"]
        tgt_id = nodes[idx + 1]["id"]
        has_tgt_guard = bool(node_when.get(tgt_id) or node_when_any.get(tgt_id))
        is_else_flag = tgt_id in node_is_else
        src_is_guarded_stop = src_node["type"] == "stop" and bool(
            node_when.get(src_id) or node_when_any.get(src_id)
        )
        # Attach `else` siblings or fallthrough after a guarded `stop` filter to the branching parent
        if (is_else_flag or src_is_guarded_stop) and idx >= 1:
            src_id = nodes[idx - 1]["id"]
            if src_is_guarded_stop and not has_tgt_guard:
                is_else_flag = True
        edges.append(
            {
                "source": src_id,
                "target": tgt_id,
                "when": node_when.get(tgt_id, []),
                "when_any": node_when_any.get(tgt_id, []),
                "is_else": is_else_flag,
            }
        )

    return DecisionGraphSpec.model_validate(
        {
            "name": graph_name,
            "version": graph_version,
            "entry": nodes[0]["id"],
            "nodes": nodes,
            "edges": edges,
        }
    )


def compile_dsl_file(path: str | Path) -> DecisionGraphSpec:
    """Read and compile a .de file into a validated DecisionGraphSpec."""
    return compile_dsl(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class DslDiagnostic:
    """Structured static/semantic lint diagnostic for a .de pipeline."""

    code: str
    severity: Literal["error", "warning"]
    message: str
    node_id: str | None = None
    location: str | None = None

    def format(self) -> str:
        loc = f"{self.location}: " if self.location else ""
        nid = f" (node {self.node_id!r})" if self.node_id else ""
        return f"{loc}[{self.code}] {self.severity.upper()}{nid}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "node_id": self.node_id,
            "location": self.location,
        }


def _question_options(q: QuestionSpec) -> set[str]:
    if isinstance(q, ChoiceQuestion):
        return set(q.criteria.keys())
    if isinstance(q, ScoreQuestion):
        if isinstance(q.criteria, list):
            return {str(i) for i in range(len(q.criteria))}
        return set(q.criteria.keys())
    if isinstance(q, NoulQuestion):
        return {"no", "yes"}
    return set()


def _valid_answer_attrs(q: QuestionSpec) -> set[str]:
    base = {"decision", "confidence", "probabilities", "type", "source"}
    if isinstance(q, ChoiceQuestion):
        return base | {"choice"}
    if isinstance(q, ScoreQuestion):
        return base | {"score", "legend"}
    if isinstance(q, NoulQuestion):
        return base | {"noul"}
    return base


def _score_bounds(q: ScoreQuestion) -> tuple[float, float]:
    opts = _question_options(q)
    nums = [float(k) for k in opts]
    return (min(nums), max(nums)) if nums else (0.0, 0.0)


def lint_dsl(
    dsl_text: str,
    *,
    known_tools: dict[str, RegisteredTool] | set[str] | None = None,
    location: str | None = None,
) -> list[DslDiagnostic]:
    """Full static + semantic linter for .de pipelines (rules DE000..DE012)."""
    try:
        spec = compile_dsl(dsl_text)
    except Exception as exc:
        return [
            DslDiagnostic(
                code="DE000",
                severity="error",
                message=f"Syntax/schema error: {exc}",
                location=location,
            )
        ]

    diags: list[DslDiagnostic] = []

    def emit(code: str, severity: Literal["error", "warning"], message: str, node_id: str | None = None) -> None:
        diags.append(
            DslDiagnostic(
                code=code,
                severity=severity,
                message=message,
                node_id=node_id,
                location=location,
            )
        )

    tool_names: set[str] | None = None
    tool_sigs: dict[str, RegisteredTool] = {}
    if isinstance(known_tools, dict):
        tool_names = set(known_tools.keys())
        tool_sigs = dict(known_tools)
    elif known_tools is not None:
        tool_names = set(known_tools)

    node_order = {n.id: idx for idx, n in enumerate(spec.nodes)}
    nodes_by_id = {n.id: n for n in spec.nodes}
    extracted_keys: dict[str, int] = {}
    extracted_referenced: set[str] = set()
    decision_questions: dict[str, tuple[int, dict[str, QuestionSpec]]] = {}
    tool_nodes: dict[str, int] = {}

    # Pass 1: symbol table + extractor validation (DE008, DE009 duplicate check)
    first_decision_idx: int | None = None
    last_decision_idx: int = -1
    for idx, n in enumerate(spec.nodes):
        if n.type == "decision":
            if first_decision_idx is None:
                first_decision_idx = idx
            last_decision_idx = idx

    for idx, n in enumerate(spec.nodes):
        if n.type == "extract":
            for ex in n.extractors:
                if ex.target in extracted_keys:
                    emit(
                        "DE009",
                        "warning",
                        f"Extractor target {ex.target!r} shadows an earlier extractor of the same name.",
                        node_id=n.id,
                    )
                else:
                    extracted_keys[ex.target] = idx
                if ex.kind in ("regex", "path"):
                    if not ex.pattern or not ex.pattern.strip():
                        emit(
                            "DE008",
                            "error",
                            f"Extractor {ex.target!r} of kind {ex.kind!r} requires a non-empty pattern.",
                            node_id=n.id,
                        )
                    elif ex.kind == "regex":
                        try:
                            re.compile(ex.pattern)
                        except re.error as exc:
                            emit(
                                "DE008",
                                "error",
                                f"Extractor {ex.target!r} has invalid regex {ex.pattern!r}: {exc}",
                                node_id=n.id,
                            )
                elif ex.pattern is not None:
                    emit(
                        "DE008",
                        "warning",
                        f"Extractor {ex.target!r} of built-in kind {ex.kind!r} ignores pattern {ex.pattern!r}.",
                        node_id=n.id,
                    )
        elif n.type == "decision":
            decision_questions[n.id] = (idx, dict(n.questions))
        elif n.type == "tool":
            tool_nodes[n.id] = idx

    # Pass 2: Reachability & orphaned `else` checks (DE006)
    by_source: dict[str, list[Any]] = {}
    incoming_by_target: dict[str, list[Any]] = {}
    for edge in spec.edges:
        by_source.setdefault(edge.source, []).append(edge)
        incoming_by_target.setdefault(edge.target, []).append(edge)

    for src, out_edges in by_source.items():
        has_guarded = any((not e.is_else) and (e.when or e.when_any) for e in out_edges)
        for e in out_edges:
            if e.is_else and not has_guarded:
                emit(
                    "DE006",
                    "error",
                    f"Orphaned 'else' on {e.target!r}: source {src!r} has no guarded sibling branch.",
                    node_id=e.target,
                )

    reachable: set[str] = set()
    bfs: deque[str] = deque([spec.entry])
    while bfs:
        curr_id = bfs.popleft()
        if curr_id in reachable:
            continue
        reachable.add(curr_id)
        curr_node = nodes_by_id[curr_id]
        # Runtime `StopNode` terminates pipeline execution immediately (no outgoing edges fire)
        if curr_node.type == "stop":
            continue
        for e in by_source.get(curr_id, []):
            if e.target not in reachable:
                bfs.append(e.target)

    for n in spec.nodes:
        if n.id not in reachable:
            emit(
                "DE006",
                "error",
                f"Node {n.id!r} is unreachable (dead code after an unguarded 'stop' or disconnected branch).",
                node_id=n.id,
            )

    # Helper to validate dot-paths and return resolved QuestionSpec metadata if under `decisions.*`
    def _check_path(
        path: str,
        consumer_idx: int,
        context_label: str,
        node_id: str,
        *,
        allow_item: bool = False,
    ) -> tuple[QuestionSpec | None, str | None, str | None]:
        parts = path.split(".")
        root = parts[0]
        if root == "item" and allow_item:
            return None, None, None
        if root == "state":
            return None, None, None
        if root == "extracted":
            if len(parts) < 2 or not parts[1]:
                emit("DE001", "error", f"{context_label}: 'extracted' path must specify a key (e.g. 'extracted.ip').", node_id)
                return None, None, None
            key = parts[1]
            extracted_referenced.add(key)
            if key not in extracted_keys or extracted_keys[key] >= consumer_idx:
                emit(
                    "DE001",
                    "error",
                    f"{context_label}: 'extracted.{key}' is not extracted by any earlier node.",
                    node_id,
                )
            return None, None, None
        if root == "tool_outputs":
            if len(parts) < 2 or not parts[1]:
                emit(
                    "DE001",
                    "error",
                    f"{context_label}: 'tool_outputs' path must specify a tool node ID.",
                    node_id,
                )
                return None, None, None
            tnid = parts[1]
            if tnid not in tool_nodes or tool_nodes[tnid] >= consumer_idx:
                emit(
                    "DE001",
                    "error",
                    f"{context_label}: tool node {tnid!r} does not precede this reference.",
                    node_id,
                )
            return None, None, None
        if root == "decisions":
            if len(parts) < 3:
                emit(
                    "DE002",
                    "error",
                    f"{context_label}: decision reference {path!r} must include 'decisions.<node>.<field>[.<attr>]'.",
                    node_id,
                )
                return None, None, None
            dnid, field = parts[1], parts[2]
            if dnid not in decision_questions or decision_questions[dnid][0] >= consumer_idx:
                emit(
                    "DE001",
                    "error",
                    f"{context_label}: decision node {dnid!r} does not precede this reference.",
                    node_id,
                )
                return None, None, None
            q_map = decision_questions[dnid][1]
            if field not in q_map:
                emit(
                    "DE002",
                    "error",
                    f"{context_label}: decision node {dnid!r} has no field {field!r}.",
                    node_id,
                )
                return None, None, None
            q = q_map[field]
            if len(parts) == 3:
                return q, None, None
            attr = parts[3]
            valid_attrs = _valid_answer_attrs(q)
            if attr not in valid_attrs:
                emit(
                    "DE002",
                    "error",
                    f"{context_label}: invalid attribute {attr!r} on {dnid}.{field} (valid: {sorted(valid_attrs)}).",
                    node_id,
                )
                return q, attr, None
            if attr == "probabilities":
                if len(parts) < 5:
                    return q, "probabilities", None
                opt_label = parts[4]
                opts = _question_options(q)
                if opt_label not in opts:
                    emit(
                        "DE003",
                        "error",
                        f"{context_label}: unknown probability label {opt_label!r} for {dnid}.{field} (valid: {sorted(opts)}).",
                        node_id,
                    )
                if len(parts) > 5:
                    emit(
                        "DE002",
                        "error",
                        f"{context_label}: unexpected trailing path after 'probabilities.{opt_label}' in {path!r}.",
                        node_id,
                    )
                return q, "probabilities", opt_label
            if attr != "legend" and len(parts) > 4:
                emit(
                    "DE002",
                    "error",
                    f"{context_label}: scalar attribute {attr!r} has no nested sub-fields in {path!r}.",
                    node_id,
                )
            return q, attr, None

        emit(
            "DE001",
            "error",
            f"{context_label}: unknown context namespace {root!r} in {path!r} "
            "(expected 'state', 'extracted', 'decisions', or 'tool_outputs').",
            node_id,
        )
        return None, None, None

    def _check_condition(cond: EdgeCondition, tgt_idx: int, tgt_id: str) -> None:
        ctx_lbl = f"Guard on {tgt_id!r}"
        q, attr, prob_opt = _check_path(cond.path, tgt_idx, ctx_lbl, tgt_id)
        if q is None or attr is None or cond.op == "exists":
            if q is not None and attr == "probabilities" and prob_opt is None and cond.op != "exists":
                emit(
                    "DE002",
                    "error",
                    f"{ctx_lbl}: 'probabilities' requires an option key (e.g. 'probabilities.<label>') for operator {cond.op!r}.",
                    tgt_id,
                )
            return

        opts = _question_options(q)
        if attr in ("decision", "choice"):
            if cond.op == "in":
                if not isinstance(cond.value, list) or not cond.value:
                    emit(
                        "DE004",
                        "error",
                        f"{ctx_lbl}: 'in' operator on {cond.path!r} requires a non-empty JSON list of option strings.",
                        tgt_id,
                    )
                    return
                for item in cond.value:
                    if not isinstance(item, str):
                        emit(
                            "DE004",
                            "error",
                            f"{ctx_lbl}: option {item!r} in {cond.path!r} must be a string literal (e.g. \"{item}\").",
                            tgt_id,
                        )
                    elif item not in opts:
                        emit(
                            "DE004",
                            "error",
                            f"{ctx_lbl}: option {item!r} is not a valid choice for {cond.path!r} (valid: {sorted(opts)}).",
                            tgt_id,
                        )
            elif cond.op in ("==", "!="):
                if not isinstance(cond.value, str):
                    emit(
                        "DE004",
                        "error",
                        f"{ctx_lbl}: {cond.path!r} is always a string; compare against \"{cond.value}\" instead of {cond.value!r}.",
                        tgt_id,
                    )
                elif cond.value not in opts:
                    emit(
                        "DE004",
                        "error",
                        f"{ctx_lbl}: value {cond.value!r} is not a valid option for {cond.path!r} (valid: {sorted(opts)}).",
                        tgt_id,
                    )
            elif not isinstance(q, ScoreQuestion):
                emit(
                    "DE004",
                    "error",
                    f"{ctx_lbl}: numeric operator {cond.op!r} is invalid on categorical {cond.path!r}.",
                    tgt_id,
                )

        elif attr in ("confidence", "noul") or (attr == "probabilities" and prob_opt is not None):
            if cond.op == "in":
                return
            if not isinstance(cond.value, (int, float)) or isinstance(cond.value, bool):
                emit(
                    "DE005",
                    "error",
                    f"{ctx_lbl}: probability/confidence field {cond.path!r} requires a numeric threshold in [0.0, 1.0].",
                    tgt_id,
                )
                return
            val = float(cond.value)
            if not (0.0 <= val <= 1.0) or (cond.op == ">" and val >= 1.0) or (cond.op == "<" and val <= 0.0):
                emit(
                    "DE005",
                    "error",
                    f"{ctx_lbl}: probability/confidence threshold {cond.op} {cond.value!r} on {cond.path!r} is out of [0.0, 1.0] bounds.",
                    tgt_id,
                )

        elif attr == "score" and isinstance(q, ScoreQuestion):
            if not isinstance(cond.value, (int, float)) or isinstance(cond.value, bool):
                emit(
                    "DE005",
                    "error",
                    f"{ctx_lbl}: expected score field {cond.path!r} requires a numeric threshold.",
                    tgt_id,
                )
                return
            lo, hi = _score_bounds(q)
            val = float(cond.value)
            if val < lo or val > hi:
                emit(
                    "DE005",
                    "error",
                    f"{ctx_lbl}: score threshold {cond.value!r} on {cond.path!r} is outside score range [{lo}, {hi}].",
                    tgt_id,
                )

    def _check_conjunction_unanchored_prob(conds: list[EdgeCondition], tgt_id: str) -> None:
        # DE007: `decisions.N.F.probabilities.OPT < tau` without constraining `decisions.N.F.decision` in same AND-group
        constrained_fields: set[tuple[str, str]] = set()
        for c in conds:
            parts = c.path.split(".")
            if len(parts) == 4 and parts[0] == "decisions" and parts[3] in ("decision", "choice"):
                constrained_fields.add((parts[1], parts[2]))
            elif len(parts) == 5 and parts[0] == "decisions" and parts[3] == "probabilities" and c.op in (">", ">="):
                constrained_fields.add((parts[1], parts[2]))

        for c in conds:
            parts = c.path.split(".")
            if (
                len(parts) == 5
                and parts[0] == "decisions"
                and parts[3] == "probabilities"
                and c.op in ("<", "<=")
                and isinstance(c.value, (int, float))
                and not isinstance(c.value, bool)
                and float(c.value) > 0.0
            ):
                dnid, field, opt = parts[1], parts[2], parts[4]
                if (dnid, field) not in constrained_fields:
                    emit(
                        "DE007",
                        "warning",
                        f"Guard on {tgt_id!r}: '{c.path} {c.op} {c.value}' has no matching "
                        f"'decisions.{dnid}.{field}.decision == \"{opt}\"' guard in the same AND-clause "
                        f"(will also match confident non-{opt!r} verdicts where P({opt}) ≈ 0).",
                        node_id=tgt_id,
                    )

    # Pass 3: Validate edge guards (DE001..DE005, DE007)
    for edge in spec.edges:
        tgt_idx = node_order[edge.target]
        if edge.when:
            for cond in edge.when:
                _check_condition(cond, tgt_idx, edge.target)
            _check_conjunction_unanchored_prob(edge.when, edge.target)
        for grp in edge.when_any:
            for cond in grp:
                _check_condition(cond, tgt_idx, edge.target)
            _check_conjunction_unanchored_prob(grp, edge.target)

    # Pass 4: Validate ToolNodes & dynamic/static tool bindings + signatures (DE010..DE012)
    def _validate_tool_params(node_id: str, t_name: str, bound_params: dict[str, str]) -> None:
        reg = tool_sigs.get(t_name)
        if reg is None:
            return
        for req_p in reg.required_params:
            if req_p not in bound_params:
                emit(
                    "DE012",
                    "error",
                    f"Tool node {node_id!r} calling {t_name!r} is missing required parameter {req_p!r}.",
                    node_id=node_id,
                )
        if not reg.accepts_var_keyword:
            for p_key in bound_params:
                if p_key not in reg.params:
                    emit(
                        "DE012",
                        "error",
                        f"Tool node {node_id!r} passes unknown parameter {p_key!r} to {t_name!r} (accepted: {reg.params}).",
                        node_id=node_id,
                    )

    for idx, n in enumerate(spec.nodes):
        if n.type != "tool":
            continue
        for arg_name, src_path in n.params.items():
            _check_path(
                src_path,
                idx,
                f"Tool {n.id!r} param {arg_name!r}",
                n.id,
                allow_item=bool(n.foreach),
            )
        if n.foreach:
            _check_path(n.foreach, idx, f"Tool {n.id!r} foreach", n.id)

        if n.tool:
            if tool_names is not None and n.tool not in tool_names:
                emit(
                    "DE010",
                    "error",
                    f"Tool node {n.id!r} references unregistered tool {n.tool!r}.",
                    node_id=n.id,
                )
            else:
                _validate_tool_params(n.id, n.tool, n.params)
        elif n.tool_from:
            q, attr, _ = _check_path(n.tool_from, idx, f"Tool {n.id!r} tool_from", n.id)
            if q is not None and attr not in ("decision", "choice"):
                emit(
                    "DE011",
                    "error",
                    f"Tool {n.id!r} tool_from {n.tool_from!r} must reference '.decision' or '.choice' (got {attr!r}).",
                    node_id=n.id,
                )
            elif q is not None and tool_names is not None:
                candidates = set(_question_options(q))
                # Narrow candidate tools by incoming edge `when` conditions on the same `tool_from` path
                in_edges = incoming_by_target.get(n.id, [])
                if len(in_edges) == 1 and in_edges[0].when and not in_edges[0].when_any:
                    for cond in in_edges[0].when:
                        if cond.path != n.tool_from:
                            continue
                        if cond.op == "==" and isinstance(cond.value, str):
                            candidates &= {cond.value}
                        elif cond.op == "!=" and isinstance(cond.value, str):
                            candidates.discard(cond.value)
                        elif cond.op == "in" and isinstance(cond.value, list):
                            candidates &= {x for x in cond.value if isinstance(x, str)}
                if not candidates:
                    emit(
                        "DE011",
                        "error",
                        f"Tool {n.id!r} tool_from {n.tool_from!r} has zero reachable tool options after guards.",
                        node_id=n.id,
                    )
                for cand in sorted(candidates):
                    if cand not in tool_names:
                        emit(
                            "DE011",
                            "error",
                            f"Tool node {n.id!r} dynamic tool_from {n.tool_from!r} can resolve to unregistered tool {cand!r}.",
                            node_id=n.id,
                        )
                    else:
                        _validate_tool_params(n.id, cand, n.params)

    # Pass 5: Unused terminal extract check (DE009)
    # Note: GraphRunner automatically injects `context["extracted"]` into every downstream DecisionNode (`graph.py:347`).
    for key, ext_idx in extracted_keys.items():
        consumed_by_decide = last_decision_idx > ext_idx
        if not consumed_by_decide and key not in extracted_referenced:
            ext_node_id = spec.nodes[ext_idx].id
            emit(
                "DE009",
                "warning",
                f"Extracted key {key!r} is never referenced by any downstream guard, tool, or decision node.",
                node_id=ext_node_id,
            )

    return diags


def lint_dsl_file(
    path: str | Path,
    *,
    known_tools: dict[str, RegisteredTool] | set[str] | None = None,
) -> list[DslDiagnostic]:
    """Read and lint a .de file."""
    p = Path(path)
    return lint_dsl(p.read_text(encoding="utf-8"), known_tools=known_tools, location=str(p))


def lint_markdown_dsl_file(
    path: str | Path,
    *,
    known_tools: dict[str, RegisteredTool] | set[str] | None = None,
) -> tuple[int, list[DslDiagnostic]]:
    """Lint complete fenced ```de / ```yaml pipeline blocks inside a Markdown document.

    Skips fragment blocks (single-line headers or blocks without a `pipeline`/`graph`
    header) and slide-abbreviated snippets containing explicit `...` elision markers.
    Returns `(blocks_checked, diagnostics)`.
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    checked = 0
    all_diags: list[DslDiagnostic] = []
    for m in re.finditer(r"```(de|yaml)\n(.*?)```", text, flags=re.DOTALL):
        body = m.group(2)
        non_comment = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if len(non_comment) < 2:
            continue
        if not non_comment[0].startswith(("pipeline ", "graph ")):
            continue
        if "..." in body:
            continue
        line_no = text[: m.start()].count("\n") + 1
        checked += 1
        all_diags.extend(
            lint_dsl(body, known_tools=known_tools, location=f"{p}:{line_no}")
        )
    return checked, all_diags


def validate_dsl(
    dsl_text: str,
    *,
    known_tools: dict[str, RegisteredTool] | set[str] | None = None,
) -> list[str]:
    """Static syntax + semantic validator for .de pipelines. Returns error strings."""
    return [d.message for d in lint_dsl(dsl_text, known_tools=known_tools) if d.severity == "error"]


def validate_dsl_file(
    path: str | Path,
    *,
    known_tools: dict[str, RegisteredTool] | set[str] | None = None,
) -> list[str]:
    """Read and statically validate a .de file."""
    return [d.message for d in lint_dsl_file(path, known_tools=known_tools) if d.severity == "error"]
