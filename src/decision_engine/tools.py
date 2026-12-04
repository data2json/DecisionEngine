"""Code-defined @tool decorator and catalog for DecisionEngine pipelines."""

from __future__ import annotations

import importlib
import inspect
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RegisteredTool:
    name: str
    fn: Callable[..., Any]
    description: str
    params: list[str]
    source: str
    required_params: list[str] = ()  # type: ignore[assignment]
    accepts_var_keyword: bool = False

    def to_metadata(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "params": self.params,
            "required_params": list(self.required_params),
            "source": self.source,
        }


_GLOBAL_TOOLS: dict[str, RegisteredTool] = {}


def tool(name: str | None = None, *, description: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a Python function as a code-defined DecisionEngine tool."""

    def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        tool_name = name or fn.__name__
        sig = inspect.signature(fn)
        params: list[str] = []
        required: list[str] = []
        has_varkw = False
        for p_name, param in sig.parameters.items():
            if p_name in {"self", "cls"}:
                continue
            if param.kind == inspect.Parameter.VAR_KEYWORD:
                has_varkw = True
                continue
            if param.kind == inspect.Parameter.VAR_POSITIONAL:
                continue
            params.append(p_name)
            if param.default is inspect.Parameter.empty:
                required.append(p_name)
        doc = (description or inspect.getdoc(fn) or "").strip()
        src = f"{fn.__module__}.{fn.__qualname__}"
        _GLOBAL_TOOLS[tool_name] = RegisteredTool(
            name=tool_name,
            fn=fn,
            description=doc,
            params=params,
            source=src,
            required_params=required,
            accepts_var_keyword=has_varkw,
        )
        return fn

    return _decorator


@tool("ip_reputation")
def ip_reputation(ip: str = "") -> dict[str, Any]:
    """Deterministic demo IP threat-intelligence lookup."""
    known_bad = {"185.220.101.4", "45.155.205.233", "194.26.135.1"}
    is_bad = ip in known_bad
    return {
        "ip": ip,
        "risk_score": 0.94 if is_bad else 0.08,
        "is_tor_exit": is_bad,
        "asn": "AS205100" if is_bad else "AS15169",
    }


@tool("echo")
def echo(message: str = "") -> dict[str, Any]:
    """Echo back a message payload (useful for pipeline smoke tests)."""
    return {"echo": message}


@tool("jc_parse")
def jc_parse(parser: str, text: str) -> dict[str, Any]:
    """Parse raw text/logs into structured JSON using the jc library (200+ parsers)."""
    import jc  # type: ignore[import-untyped]

    parsed = jc.parse(parser, text if isinstance(text, str) else str(text))
    return {"parser": parser, "parsed": parsed}


@tool("grok_extract")
def grok_extract(pattern: str, text: str) -> dict[str, Any]:
    """Extract named fields from a log line using a Logstash Grok pattern."""
    from pygrok import Grok  # type: ignore[import-untyped]

    matched = Grok(pattern).match(text if isinstance(text, str) else str(text))
    return {"matched": matched is not None, "fields": matched or {}}


@tool("order_lookup")
def order_lookup(order_id: str, email: str | None = None) -> dict[str, Any]:
    """Deterministic demo e-commerce order lookup for refund/fraud pipelines."""
    return {
        "order_id": order_id,
        "email": email,
        "days_since_delivery": 3,
        "amount_usd": 149.99,
        "within_return_window": True,
        "prior_refunds": 0,
    }


@tool("http_head_check")
def http_head_check(url: str) -> dict[str, Any]:
    """Deterministic demo HTTP health/status lookup for support routing pipelines."""
    return {
        "url": url,
        "status_code": 502,
        "healthy": False,
        "latency_ms": 412,
    }


def load_configured_tool_modules() -> None:
    """Import any comma-separated modules listed in DECISION_TOOL_MODULES."""
    raw = os.environ.get("DECISION_TOOL_MODULES", "").strip()
    if not raw:
        return
    for mod in (m.strip() for m in raw.split(",") if m.strip()):
        importlib.import_module(mod)


def list_code_tools() -> list[RegisteredTool]:
    load_configured_tool_modules()
    return [_GLOBAL_TOOLS[k] for k in sorted(_GLOBAL_TOOLS.keys())]


def get_code_tool(name: str) -> RegisteredTool | None:
    load_configured_tool_modules()
    return _GLOBAL_TOOLS.get(name)


def invoke_code_tool(name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Execute a code-defined tool and return output + elapsed_ms."""
    entry = get_code_tool(name)
    if entry is None:
        raise KeyError(f"Unknown code-defined tool: {name!r}")
    t0 = time.perf_counter()
    output = entry.fn(**params)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "tool": name,
        "output": output,
        "elapsed_ms": round(elapsed_ms, 2),
    }
