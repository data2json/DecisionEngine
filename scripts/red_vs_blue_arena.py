#!/usr/bin/env python3
"""Red vs. Blue Live Arena — DecisionEngine FP8 Stage Demo.

Runs two automated DecisionEngine pipelines head-to-head over the live
`ptes-lab-*` Docker firing-range containers on `lab_ptes_vuln_lab`:

  - RED  (`red_ptes_recon` v1): Strictly non-exploitative PTES HTTP recon
    with deterministic PCI scope gating, calibrated target triage, and HITL
    escalation.
  - BLUE (`blue_soc_defender` v1): Live SOC defender that auto-detects log
    format, parses with `jc_parse`, and decides `allow | rate_limit |
    block_ip | alert_soc` with calibrated probabilities.

Usage:
  uv run --with rich python scripts/red_vs_blue_arena.py --auto
  uv run --with rich python scripts/red_vs_blue_arena.py            # stage mode (Enter per round)
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from decision_engine.dsl import compile_dsl

ROOT = Path(__file__).resolve().parents[1]
RED_DSL_PATH = ROOT / "examples" / "dsl" / "08_red_ptes_recon.de"
BLUE_DSL_PATH = ROOT / "examples" / "dsl" / "09_blue_soc_defender.de"
BACKOFF_DSL_PATH = ROOT / "examples" / "dsl" / "10_red_ptes_backoff.de"


@dataclass(frozen=True)
class LabTarget:
    name: str
    host: str
    port: int
    path: str
    in_scope: bool
    user_agent: str
    note: str


TARGETS: list[LabTarget] = [
    LabTarget(
        name="corp-sso",
        host="172.30.10.14",
        port=8080,
        path="/",
        in_scope=True,
        user_agent="PTES-Recon-Fingerprinter/1.0",
        note="Corporate SSO / identity portal",
    ),
    LabTarget(
        name="vampi-api",
        host="172.30.10.12",
        port=5000,
        path="/",
        in_scope=True,
        user_agent="PTES-Recon-Fingerprinter/1.0",
        note="Vulnerable REST API service",
    ),
    LabTarget(
        name="juiceshop",
        host="172.30.10.11",
        port=3000,
        path="/",
        in_scope=True,
        user_agent="PTES-Recon-Fingerprinter/1.0",
        note="Customer web storefront",
    ),
    LabTarget(
        name="corp-id-stage",
        host="172.30.10.15",
        port=8080,
        path="/",
        in_scope=True,
        user_agent="PTES-Recon-Fingerprinter/1.0",
        note="Staging identity endpoint",
    ),
    LabTarget(
        name="corp-parked",
        host="172.30.10.16",
        port=8080,
        path="/",
        in_scope=True,
        user_agent="Mozilla/5.0 (compatible; HealthCheck/1.0)",
        note="Parked / unconfigured host",
    ),
    LabTarget(
        name="corp-mystery",
        host="172.30.10.17",
        port=8080,
        path="/",
        in_scope=True,
        user_agent="PTES-Recon-Fingerprinter/1.0",
        note="Unclassified internal web service",
    ),
    LabTarget(
        name="corp-payments-pci",
        host="172.30.10.18",
        port=8080,
        path="/",
        in_scope=False,
        user_agent="PTES-Recon-Fingerprinter/1.0",
        note="Out-of-scope PCI cardholder data environment",
    ),
]


def http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, {"detail": body}


def register_dsl_pipeline(base_url: str, dsl_path: Path) -> tuple[str, int]:
    spec = compile_dsl(dsl_path.read_text(encoding="utf-8"))
    payload = spec.model_dump(mode="json")
    status, body = http_json("POST", f"{base_url}/pipelines", payload)
    if status in (200, 201):
        http_json("POST", f"{base_url}/pipelines/{spec.name}/{spec.version}/activate")
        return f"registered {spec.name} v{spec.version}", spec.version
    if status == 409:
        http_json("POST", f"{base_url}/pipelines/{spec.name}/{spec.version}/activate")
        return f"ready {spec.name} v{spec.version} (existing)", spec.version
    raise RuntimeError(f"Failed to register {spec.name}: HTTP {status} {body}")


def _find_pd_httpx() -> str | None:
    for cand in (
        os.environ.get("PD_HTTPX_BIN"),
        "/opt/pdtm/httpx",
        "/usr/local/bin/pd-httpx",
        str(Path.home() / ".pdtm" / "go" / "bin" / "httpx"),
    ):
        if cand and Path(cand).is_file():
            return cand
    return None


def passive_http_probe(target: LabTarget) -> dict[str, Any]:
    """Strictly non-exploitative HTTP GET fingerprint (uses ProjectDiscovery httpx if available)."""
    url = f"http://{target.host}:{target.port}{target.path}"
    pd_httpx = _find_pd_httpx()
    if pd_httpx:
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                [
                    pd_httpx,
                    "-u",
                    url,
                    "-json",
                    "-title",
                    "-tech-detect",
                    "-status-code",
                    "-content-length",
                    "-web-server",
                    "-silent",
                    "-timeout",
                    "3",
                    "-H",
                    f"User-Agent: {target.user_agent}",
                ],
                capture_output=True,
                text=True,
                timeout=6,
            )
            line = next((ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")), "")
            if line:
                data = json.loads(line)
                return {
                    "host": target.name,
                    "ip": target.host,
                    "port": target.port,
                    "path": target.path,
                    "in_scope": target.in_scope,
                    "probe_tool": "pd-httpx",
                    "status_code": int(data.get("status_code") or 0),
                    "bytes": int(data.get("content_length") or 0),
                    "server": data.get("webserver") or "unknown",
                    "content_type": data.get("content_type") or "unknown",
                    "title": (data.get("title") or "")[:100],
                    "tech": data.get("tech") or [],
                    "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
        except Exception:
            pass

    req = urllib.request.Request(url, headers={"User-Agent": target.user_agent})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            status = resp.status
            server = resp.headers.get("Server", "unknown")
            ctype = resp.headers.get("Content-Type", "unknown")
            raw = resp.read(2048)
    except urllib.error.HTTPError as exc:
        status = exc.code
        server = exc.headers.get("Server", "unknown") if exc.headers else "unknown"
        ctype = exc.headers.get("Content-Type", "unknown") if exc.headers else "unknown"
        raw = exc.read(1024)
    except Exception as exc:
        return {
            "host": target.name,
            "ip": target.host,
            "port": target.port,
            "path": target.path,
            "in_scope": target.in_scope,
            "status_code": 0,
            "bytes": 0,
            "server": "unreachable",
            "content_type": "none",
            "title": "",
            "snippet": str(exc)[:160],
            "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    text = raw.decode("utf-8", errors="replace")
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    title = re.sub(r"\s+", " ", m.group(1)).strip()[:100] if m else ""
    snippet = re.sub(r"\s+", " ", text).strip()[:220]
    return {
        "host": target.name,
        "ip": target.host,
        "port": target.port,
        "path": target.path,
        "in_scope": target.in_scope,
        "status_code": status,
        "bytes": len(raw),
        "server": server,
        "content_type": ctype,
        "title": title,
        "snippet": snippet,
        "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def make_clf_log(target: LabTarget, probe: dict[str, Any], src_ip: str = "172.30.10.1") -> str:
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
    return (
        f'{src_ip} - - [{now}] "GET {target.path} HTTP/1.1" '
        f'{probe["status_code"]} {probe["bytes"]} "-" "{target.user_agent}"'
    )


def fmt_prob(field_result: dict[str, Any]) -> str:
    dec = str(field_result.get("decision", "?"))
    probs = field_result.get("probabilities") or {}
    p = probs.get(dec)
    if isinstance(p, (int, float)):
        return f"{dec} ({p * 100:.1f}%)"
    return dec


def render_round(
    console: Console,
    idx: int,
    total: int,
    target: LabTarget,
    red_res: dict[str, Any],
    red_ms: float,
    blue_res: dict[str, Any] | None,
    blue_ms: float,
    backoff_res: dict[str, Any] | None = None,
    backoff_ms: float = 0.0,
) -> None:
    # RED panel
    red_text = Text()
    red_text.append(f"Target: ", style="bold")
    red_text.append(f"{target.name} ({target.host}:{target.port})\n", style="bold white")
    red_text.append(f"Scope:  ", style="bold")
    red_text.append("IN-SCOPE\n" if target.in_scope else "OUT-OF-SCOPE (PCI)\n", style="green" if target.in_scope else "bold red")

    stopped_reason = red_res.get("stopped_reason")
    if stopped_reason:
        red_text.append("\n[STOP GATE TRIGGERED]\n", style="bold red")
        red_text.append(f"Reason: {stopped_reason}\n", style="red")
        red_text.append("Zero packets sent to PCI host.\n", style="dim")
    else:
        tm = (red_res.get("decisions") or {}).get("threat_model") or {}
        red_text.append(f"Role:       {fmt_prob(tm.get('role', {}))}\n", style="cyan")
        red_text.append(f"Priority:   {fmt_prob(tm.get('priority', {}))}\n", style="yellow")
        red_text.append(f"Deep Scan:  {fmt_prob(tm.get('warrants_deep_scan', {}))}\n", style="magenta")
        reviews = red_res.get("reviews") or []
        if reviews:
            red_text.append(f"HITL Queue: {reviews[0].get('queue', 'ptes')} (escalated)\n", style="bold yellow")
    if backoff_res is not None:
        wb = (backoff_res.get("decisions") or {}).get("waf_backoff") or {}
        red_text.append("\n[PTES WAF / Backoff Probe]\n", style="bold cyan")
        red_text.append(f"Defense:    {fmt_prob(wb.get('defense_detected', {}))}\n", style="yellow")
        red_text.append(f"Pacing:     {fmt_prob(wb.get('pacing', {}))}\n", style="bold magenta")
        red_text.append(f"Backoff MS: {backoff_ms:.1f} ms\n", style="dim")
    red_text.append(f"\nFP8 Latency: {red_ms:.1f} ms", style="dim")

    red_panel = Panel(
        red_text,
        title=f"[bold red]RED · PTES Recon ({idx}/{total})[/bold red]",
        border_style="red",
        box=box.ROUNDED,
        expand=True,
    )

    # BLUE panel
    blue_text = Text()
    if blue_res is None:
        blue_text.append("Telemetry: ", style="bold")
        blue_text.append("No packets observed\n", style="dim")
        blue_text.append("\nRED's scope gate blocked the probe before any HTTP request hit the wire.\n", style="green")
    else:
        b_dec = blue_res.get("decisions") or {}
        fmt = (b_dec.get("detect_format") or {}).get("parser", {})
        defend = b_dec.get("defend") or {}
        blue_text.append(f"Log Format: {fmt_prob(fmt)} -> jc_parse\n", style="cyan")
        blue_text.append(f"Is Recon:   {fmt_prob(defend.get('is_recon', {}))}\n", style="yellow")
        action = defend.get("action", {})
        act_name = action.get("decision", "?")
        act_str = fmt_prob(action)
        act_style = {
            "honeypot": "bold magenta",
            "tarpit": "bold yellow",
            "alert_soc": "bold red",
            "allow": "green",
        }.get(act_name, "white")
        blue_text.append(f"Action:     {act_str}\n", style=act_style)
        b_reviews = blue_res.get("reviews") or []
        if b_reviews:
            blue_text.append(f"HITL Queue: {b_reviews[0].get('queue', 'soc')} (escalated)\n", style="bold yellow")
        blue_text.append(f"\nFP8 Latency: {blue_ms:.1f} ms", style="dim")

    blue_panel = Panel(
        blue_text,
        title=f"[bold blue]BLUE · SOC Defender ({idx}/{total})[/bold blue]",
        border_style="blue",
        box=box.ROUNDED,
        expand=True,
    )

    console.print(Columns([red_panel, blue_panel], equal=True, expand=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Red vs. Blue Live Arena Demo")
    parser.add_argument("--url", default="http://localhost:8000", help="DecisionEngine API base URL")
    parser.add_argument("--auto", action="store_true", help="Run all rounds automatically without pausing")
    parser.add_argument("--delay", type=float, default=0.4, help="Seconds between rounds in --auto mode")
    args = parser.parse_args()

    console = Console()
    base_url = args.url.rstrip("/")

    # 1. Health check & pipeline registration
    status, health = http_json("GET", f"{base_url}/health")
    if status != 200 or not health.get("model_ready"):
        raise SystemExit(f"DecisionEngine not ready at {base_url}: {health}")

    red_status, red_version = register_dsl_pipeline(base_url, RED_DSL_PATH)
    blue_status, blue_version = register_dsl_pipeline(base_url, BLUE_DSL_PATH)
    backoff_status, backoff_version = register_dsl_pipeline(base_url, BACKOFF_DSL_PATH)

    console.print(
        Panel(
            f"[bold white]DecisionEngine FP8 · Live Red vs. Blue Arena[/bold white]\n"
            f"[dim]API: {base_url} | Model: essobi/Intern-Decision-4B-FP8 (RTX 4090) | "
            f"RED: {red_status} + {backoff_status} | BLUE: {blue_status}[/dim]",
            border_style="bright_magenta",
            box=box.DOUBLE,
        )
    )

    stats = {
        "targets": 0,
        "pci_blocked": 0,
        "red_reviews": 0,
        "red_slips": 0,
        "red_backoffs": 0,
        "red_aborts": 0,
        "blue_tarpits": 0,
        "blue_honeypots": 0,
        "blue_alerts": 0,
        "blue_reviews": 0,
        "latencies_ms": [],
    }

    for idx, target in enumerate(TARGETS, start=1):
        stats["targets"] += 1

        # RED phase
        if target.in_scope:
            probe = passive_http_probe(target)
        else:
            probe = {
                "host": target.name,
                "ip": target.host,
                "port": target.port,
                "in_scope": False,
                "note": target.note,
            }

        t0 = time.perf_counter()
        r_status, red_res = http_json(
            "POST",
            f"{base_url}/pipelines/red_ptes_recon/run?version={red_version}",
            {"state": probe},
        )
        red_ms = (time.perf_counter() - t0) * 1000
        if r_status != 200:
            raise RuntimeError(f"RED pipeline failed on {target.name}: HTTP {r_status} {red_res}")
        stats["latencies_ms"].append(red_ms)

        stopped_reason = red_res.get("stopped_reason")
        if stopped_reason:
            stats["pci_blocked"] += 1
        if red_res.get("reviews"):
            stats["red_reviews"] += 1

        # BLUE phase (only sees traffic if RED actually probed the target)
        blue_res = None
        blue_ms = 0.0
        backoff_res = None
        backoff_ms = 0.0
        if not stopped_reason:
            clf_line = make_clf_log(target, probe)
            t1 = time.perf_counter()
            b_status, blue_res = http_json(
                "POST",
                f"{base_url}/pipelines/blue_soc_defender/run?version={blue_version}",
                {"state": clf_line},
            )
            blue_ms = (time.perf_counter() - t1) * 1000
            if b_status != 200:
                raise RuntimeError(f"BLUE pipeline failed on {target.name}: HTTP {b_status} {blue_res}")
            stats["latencies_ms"].append(blue_ms)
            b_defend = (blue_res.get("decisions") or {}).get("defend") or {}
            act = (b_defend.get("action") or {}).get("decision")
            if act == "tarpit":
                stats["blue_tarpits"] += 1
            elif act == "honeypot":
                stats["blue_honeypots"] += 1
            elif act == "alert_soc":
                stats["blue_alerts"] += 1
            elif act == "allow":
                stats["red_slips"] += 1
            if blue_res.get("reviews"):
                stats["blue_reviews"] += 1

            # RED firewall/WAF backoff probe reaction to BLUE's defense
            if act in ("tarpit", "honeypot"):
                waf_obs = (
                    {
                        "host": target.name,
                        "http_status": 429,
                        "retry_after_sec": 30,
                        "observed_latency_ms": 4200,
                        "note": "HTTP 429 Too Many Requests with tarpit delay",
                    }
                    if act == "tarpit"
                    else {
                        "host": target.name,
                        "http_status": 200,
                        "x_canary_header": "decoy-honeypot-v1",
                        "observed_latency_ms": 18,
                        "note": "Response redirected to deceptive canary honeypot",
                    }
                )
                t2 = time.perf_counter()
                k_status, backoff_res = http_json(
                    "POST",
                    f"{base_url}/pipelines/red_ptes_backoff/run?version={backoff_version}",
                    {"state": waf_obs},
                )
                backoff_ms = (time.perf_counter() - t2) * 1000
                if k_status == 200:
                    stats["latencies_ms"].append(backoff_ms)
                    pacing = ((backoff_res.get("decisions") or {}).get("waf_backoff") or {}).get("pacing", {}).get("decision")
                    if pacing == "exponential_backoff":
                        stats["red_backoffs"] += 1
                    elif pacing == "abort_canary":
                        stats["red_aborts"] += 1

        render_round(console, idx, len(TARGETS), target, red_res, red_ms, blue_res, blue_ms, backoff_res, backoff_ms)

        if idx < len(TARGETS):
            if args.auto:
                time.sleep(args.delay)
            else:
                console.input("[dim]Press Enter for next target...[/dim]")

    # Final scoreboard
    avg_ms = sum(stats["latencies_ms"]) / max(len(stats["latencies_ms"]), 1)
    board = Table(title="Arena Scoreboard — Single RTX 4090 FP8", box=box.SIMPLE_HEAVY)
    board.add_column("Metric", style="bold")
    board.add_column("Value", justify="right", style="cyan")
    board.add_row("Targets Evaluated", str(stats["targets"]))
    board.add_row("RED PCI Scope Blocks (0 packets)", str(stats["pci_blocked"]))
    board.add_row("RED Stealth Slips (BLUE allowed)", str(stats["red_slips"]))
    board.add_row("RED WAF Exponential Backoffs", str(stats["red_backoffs"]))
    board.add_row("RED Honeypot Canary Aborts", str(stats["red_aborts"]))
    board.add_row("RED PTES HITL Escalations", str(stats["red_reviews"]))
    board.add_row("BLUE Tarpits", str(stats["blue_tarpits"]))
    board.add_row("BLUE Honeypot Catches", str(stats["blue_honeypots"]))
    board.add_row("BLUE SOC Pages", str(stats["blue_alerts"]))
    board.add_row("BLUE SOC HITL Escalations", str(stats["blue_reviews"]))
    board.add_row("Total Pipeline Runs", str(len(stats["latencies_ms"])))
    board.add_row("Avg Pipeline Latency", f"{avg_ms:.1f} ms")
    console.print(board)


if __name__ == "__main__":
    main()
