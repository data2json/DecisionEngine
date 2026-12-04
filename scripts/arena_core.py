#!/usr/bin/env python3
"""Shared Modular Engine for DecisionEngine Red vs. Blue PTES Arena.

Single source of truth for:
  - Target definitions, DSL paths, and HTTP/pipeline registration helpers
  - Non-exploitative PTES Phase 1-4 tool execution & offline CVE banner lookup
  - Unified `v11` RED (`target_policy`, O(1) `active_candidates[:6]`, `blue_signals`
    -> `pivot_stealth`, `parked_noise` early-exit, inline Phase 4 `passive_va`)
    + `v6` BLUE (behavioral recon + non-repeating active deception ladder)

Powers `arena_trace_gen.py`, `arena_web.py` (`:8090`), and `pew_pew_tui.py`
via a lightweight `on_event` callback with zero duplicated FSM/policy logic.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from decision_engine.dsl import compile_dsl

ROOT = Path(__file__).resolve().parents[1]
RED_DSL_PATH = ROOT / "examples" / "dsl" / "08_red_ptes_recon.de"
BLUE_DSL_PATH = ROOT / "examples" / "dsl" / "09_blue_soc_defender.de"
BACKOFF_DSL_PATH = ROOT / "examples" / "dsl" / "10_red_ptes_backoff.de"
RED_LOOP_DSL = ROOT / "examples" / "dsl" / "11_red_agent_loop.de"
BLUE_LOOP_DSL = ROOT / "examples" / "dsl" / "12_blue_agent_loop.de"
RED_VA_DSL = ROOT / "examples" / "dsl" / "13_red_ptes_vuln_analysis.de"

STEALTH_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
ENUM_TOOLS = ("nmap_service_scan", "katana_crawl", "well_known_audit", "api_spec_check")
AUDIT_TOOLS = ("header_audit", "cookie_cors_audit")
STAGE_RANK = {"UNKNOWN": 0, "PORT_OPEN": 1, "FINGERPRINTED": 2, "ENUMERATED": 3, "AUDITED": 4}

OFFLINE_CVE_DB: list[tuple[str, str]] = [
    ("werkzeug", "CVE-2024-34069 (Werkzeug debugger/banner exposure)"),
    ("express", "CVE-2024-29041 (Express open redirect / header exposure)"),
    ("nginx", "CVE-2023-44487 (nginx HTTP/2 Rapid Reset advisory)"),
    ("apache", "CVE-2024-38476 (Apache HTTP Server advisory)"),
    ("python", "CWE-200 (Python BaseHTTP/Werkzeug dev server banner leak)"),
]

SYSTEM_PROMPTS = {
    "red_agent_loop": "You are RED, an autonomous non-exploitative PTES controller. Given active_candidates, choose next_move, target_policy, and passive PTES tool.",
    "red_ptes_recon": "You are RED's PTES Threat Modeler. Classify the discovered HTTP service role, priority (0-3), and whether deeper enumeration is warranted.",
    "red_ptes_vuln_analysis": "You are RED's PTES Phase 4 Passive Vulnerability Analyst. Classify passive findings and severity (0-3) without active exploitation.",
    "blue_agent_loop": "You are BLUE, an autonomous SOC Defender on a shared IP (no IP blocking or tarpits). Parse the access log and choose allow, degrade_banner, inject_canary, honeypot, or hold_hardened.",
}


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
        http_json("PATCH", f"{base_url}/pipelines/{spec.name}/{spec.version}/promote", {"target_status": "active"})
        return f"registered {spec.name} v{spec.version}", spec.version
    if status == 409:
        http_json("PATCH", f"{base_url}/pipelines/{spec.name}/{spec.version}/promote", {"target_status": "active"})
        return f"ready {spec.name} v{spec.version} (existing)", spec.version
    raise RuntimeError(f"Failed to register {spec.name}: HTTP {status} {body}")


def register_all_arena_pipelines(base_url: str) -> dict[str, int]:
    return {
        "red_recon": register_dsl_pipeline(base_url, RED_DSL_PATH)[1],
        "red_va": register_dsl_pipeline(base_url, RED_VA_DSL)[1],
        "red_loop": register_dsl_pipeline(base_url, RED_LOOP_DSL)[1],
        "blue_loop": register_dsl_pipeline(base_url, BLUE_LOOP_DSL)[1],
    }


def lookup_offline_cves(banner: str) -> list[str]:
    low = (banner or "").lower()
    return [cve for kw, cve in OFFLINE_CVE_DB if kw in low]


def _find_pdtm(name: str) -> str | None:
    env_override = os.environ.get("PD_HTTPX_BIN") if name == "httpx" else None
    candidates = [
        env_override,
        f"/opt/pdtm/{name}",
        f"/usr/local/bin/pd-{name}",
        str(Path.home() / ".pdtm" / "go" / "bin" / name),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return None


def next_legal_tools(stage: str, tools_run: list[str]) -> list[str]:
    if stage == "UNKNOWN":
        return ["naabu_ports", "nmap_service_scan"]
    if stage == "PORT_OPEN":
        return ["httpx_fingerprint"]
    if stage == "FINGERPRINTED":
        return [t for t in ENUM_TOOLS if t not in tools_run]
    if stage == "ENUMERATED":
        return [t for t in AUDIT_TOOLS if t not in tools_run]
    if stage == "AUDITED":
        return ["passive_va"]
    return []


def passive_http_probe(target: LabTarget) -> dict[str, Any]:
    """Strictly non-exploitative HTTP GET fingerprint (uses ProjectDiscovery httpx if available)."""
    url = f"http://{target.host}:{target.port}{target.path}"
    pd_httpx = _find_pdtm("httpx")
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


def run_ptes_tool(tool_name: str, target: LabTarget, open_ports: list[int] | None = None) -> dict[str, Any]:
    """Execute the chosen non-exploitative PTES tool against a live lab container."""
    url = f"http://{target.host}:{target.port}{target.path}"
    t0 = time.perf_counter()

    if tool_name == "nmap_service_scan":
        try:
            ports_arg = ",".join(str(p) for p in sorted(set(open_ports or [target.port])))
            proc = subprocess.run(
                [
                    "nmap", "-sT", "-sV", "--version-intensity", "2", "-T4", "-n", "-Pn",
                    "--max-rtt-timeout", "300ms", "-p", ports_arg, "--open", "-oG", "-", target.host,
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            services: dict[str, dict[str, str]] = {}
            for m in re.finditer(r"(\d+)/open/tcp//([^/]*)/[^/]*/([^/,]*)", proc.stdout):
                p, svc, ver = m.group(1), m.group(2).strip() or "tcp", m.group(3).strip()
                services[p] = {"proto": "tcp", "service": svc, "version": ver, "stage": "PORT_OPEN"}
            port_nums = sorted(int(p) for p in services)
            return {
                "host": target.name, "ip": target.host, "port": port_nums[0] if port_nums else target.port,
                "path": target.path, "in_scope": target.in_scope, "probe_tool": "nmap",
                "open_ports": port_nums, "services": services,
                "status_code": 200 if port_nums else 0, "bytes": len(proc.stdout),
                "server": next((s["version"] or s["service"] for s in services.values()), "nmap-sv"),
                "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception:
            pass

    naabu_bin = _find_pdtm("naabu")
    if tool_name == "naabu_ports" and naabu_bin:
        try:
            scan_ports = ",".join(sorted({str(target.port), "80", "443", "3000", "5000", "5013", "8080"}))
            proc = subprocess.run(
                [naabu_bin, "-host", target.host, "-p", scan_ports, "-silent", "-timeout", "1000"],
                capture_output=True,
                text=True,
                timeout=6,
            )
            port_nums = sorted(
                {int(ln.rsplit(":", 1)[1]) for ln in proc.stdout.splitlines() if ":" in ln and ln.rsplit(":", 1)[1].strip().isdigit()}
            )
            return {
                "host": target.name, "ip": target.host, "port": port_nums[0] if port_nums else target.port,
                "path": target.path, "in_scope": target.in_scope, "probe_tool": "naabu", "open_ports": port_nums,
                "status_code": 200 if port_nums else 0, "bytes": len(proc.stdout), "server": "naabu",
                "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception:
            pass

    katana_bin = _find_pdtm("katana")
    if tool_name == "katana_crawl" and katana_bin:
        try:
            proc = subprocess.run(
                [katana_bin, "-u", url, "-d", "1", "-silent", "-timeout", "3", "-H", f"User-Agent: {target.user_agent}"],
                capture_output=True,
                text=True,
                timeout=6,
            )
            links = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][:15]
            paths = sorted({re.sub(r"^https?://[^/]+", "", u) or "/" for u in links})[:12]
            interesting = [
                f"endpoint {p}" for p in paths
                if any(k in p.lower() for k in ("oauth", "token", "login", "admin", "api/", "graphql", "metrics"))
            ]
            return {
                "host": target.name, "ip": target.host, "port": target.port, "path": target.path,
                "in_scope": target.in_scope, "probe_tool": "katana", "discovered_links": len(links),
                "endpoints": paths, "passive_findings": interesting,
                "status_code": 200 if links else 404, "bytes": len(proc.stdout), "server": "katana",
                "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception:
            pass

    if tool_name == "well_known_audit":
        found_paths: list[str] = []
        checks = (
            ("/robots.txt", "text/plain", ("user-agent:", "disallow:", "allow:")),
            ("/sitemap.xml", "xml", ("<urlset", "<sitemapindex")),
            ("/.well-known/openid-configuration", "json", ("issuer", "authorization_endpoint")),
            ("/.well-known/security.txt", "text/plain", ("contact:", "expires:")),
        )
        for p, expect_ct, markers in checks:
            try:
                req = urllib.request.Request(f"http://{target.host}:{target.port}{p}", headers={"User-Agent": target.user_agent})
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    ct = (resp.headers.get("Content-Type") or "").lower()
                    body = resp.read(1024).decode("utf-8", errors="replace").lower()
                    if resp.status == 200 and expect_ct in ct and any(m in body for m in markers):
                        found_paths.append(p)
            except Exception:
                pass
        return {
            "host": target.name, "ip": target.host, "port": target.port, "path": "/robots.txt",
            "in_scope": target.in_scope, "probe_tool": "well_known_audit", "status_code": 200 if found_paths else 404,
            "bytes": len(found_paths) * 64, "server": "http",
            "passive_findings": [f"exposed {p}" for p in found_paths],
            "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    if tool_name == "api_spec_check":
        found_specs: list[str] = []
        spec_routes: list[str] = []
        for p in ("/openapi.json", "/api/v1/openapi.json", "/swagger.json", "/api-docs", "/graphql", "/graphiql"):
            try:
                req = urllib.request.Request(f"http://{target.host}:{target.port}{p}", headers={"User-Agent": target.user_agent})
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    ct = (resp.headers.get("Content-Type") or "").lower()
                    body = resp.read(16384).decode("utf-8", errors="replace")
                    low = body.lower()
                    if p in ("/graphql", "/graphiql") and resp.status in (200, 400) and any(k in low for k in ("graphql", "graphiql", "query")):
                        found_specs.append(p)
                    elif resp.status == 200 and "json" in ct and any(k in low for k in ('"openapi"', '"swagger"', '"paths"')):
                        found_specs.append(p)
                        try:
                            doc = json.loads(body)
                            if isinstance(doc.get("paths"), dict):
                                spec_routes.extend(list(doc["paths"].keys())[:10])
                        except Exception:
                            pass
            except Exception:
                pass
        pf = [f"api spec {p}" for p in found_specs]
        if spec_routes:
            pf.append(f"openapi routes ({len(spec_routes)}): {', '.join(spec_routes[:4])}")
        return {
            "host": target.name, "ip": target.host, "port": target.port, "path": "/openapi.json",
            "in_scope": target.in_scope, "probe_tool": "api_spec_check", "status_code": 200 if found_specs else 404,
            "bytes": len(found_specs) * 128, "server": "http", "passive_findings": pf, "endpoints": spec_routes,
            "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    if tool_name == "cookie_cors_audit":
        issues: list[str] = []
        status_code = 0
        try:
            req = urllib.request.Request(url, method="OPTIONS", headers={"User-Agent": target.user_agent, "Origin": "https://example.invalid"})
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                status_code = resp.status
                if resp.headers.get("Access-Control-Allow-Origin", "") == "*":
                    issues.append("CORS wildcard (*)")
                for ck in resp.headers.get_all("Set-Cookie") or []:
                    low = ck.lower()
                    if "httponly" not in low or "secure" not in low:
                        issues.append("cookie missing HttpOnly/Secure")
                        break
        except Exception:
            pass
        return {
            "host": target.name, "ip": target.host, "port": target.port, "path": target.path,
            "in_scope": target.in_scope, "probe_tool": "cookie_cors_audit", "status_code": status_code or 200,
            "bytes": 0, "server": "http", "passive_findings": issues,
            "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    if tool_name in ("header_audit", "stealth_reprobe"):
        req = urllib.request.Request(url, headers={"User-Agent": target.user_agent})
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                missing = [h for h in ("strict-transport-security", "content-security-policy", "x-frame-options") if h not in hdrs]
                passive_hits: list[str] = []
                for leak_hdr in ("server", "x-powered-by", "x-aspnet-version", "x-generator"):
                    if hdrs.get(leak_hdr):
                        val = hdrs[leak_hdr]
                        passive_hits.append(f"banner {leak_hdr}: {val}")
                        passive_hits.extend(lookup_offline_cves(val))
                for ck in resp.headers.get_all("Set-Cookie") or []:
                    low = ck.lower()
                    if "httponly" not in low or "secure" not in low:
                        passive_hits.append("cookie missing HttpOnly/Secure")
                        break
                raw = resp.read(512)
                return {
                    "host": target.name, "ip": target.host, "port": target.port, "path": target.path,
                    "in_scope": target.in_scope, "probe_tool": tool_name, "status_code": resp.status,
                    "bytes": len(raw), "server": hdrs.get("server", "unknown"), "missing_headers": missing,
                    "passive_findings": passive_hits,
                    "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
        except urllib.error.HTTPError as exc:
            return {
                "host": target.name, "ip": target.host, "port": target.port, "path": target.path,
                "in_scope": target.in_scope, "probe_tool": tool_name, "status_code": exc.code,
                "bytes": 0, "server": "unknown", "probe_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception:
            pass

    return passive_http_probe(target)


def make_clf_log(target: LabTarget, probe: dict[str, Any], src_ip: str = "172.30.10.1") -> str:
    now = datetime.datetime.now(datetime.UTC).strftime("%d/%b/%Y:%H:%M:%S +0000")
    return (
        f'{src_ip} - - [{now}] "GET {probe.get("path", target.path)} HTTP/1.1" '
        f'{probe.get("status_code", 0)} {probe.get("bytes", 0)} "-" "{target.user_agent}"'
    )


def fmt_prob(field_result: dict[str, Any]) -> str:
    dec = str(field_result.get("decision", "?"))
    probs = field_result.get("probabilities") or {}
    p = probs.get(dec)
    if isinstance(p, (int, float)):
        return f"{dec} ({p * 100:.1f}%)"
    return dec


def evidence_sha256(probe: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(probe, sort_keys=True).encode("utf-8")).hexdigest()[:8]


def rank_targets_by_policy(
    unfinished: list[LabTarget],
    host_dossier: dict[str, dict[str, Any]],
    target_policy: str,
) -> list[LabTarget]:
    if target_policy == "unprobed_first":
        return sorted(
            unfinished,
            key=lambda t: (STAGE_RANK.get(host_dossier[t.name]["stage"], 9), -host_dossier[t.name]["priority"]),
        )
    if target_policy == "most_progressed":
        return sorted(
            unfinished,
            key=lambda t: (-STAGE_RANK.get(host_dossier[t.name]["stage"], 0), -host_dossier[t.name]["priority"]),
        )
    if target_policy == "blue_flagged":
        return sorted(
            unfinished,
            key=lambda t: (-len(host_dossier[t.name]["blue_signals"]), -host_dossier[t.name]["priority"]),
        )
    return sorted(
        unfinished,
        key=lambda t: (-host_dossier[t.name]["priority"], STAGE_RANK.get(host_dossier[t.name]["stage"], 0)),
    )


async def run_arena_engine(
    *,
    base_url: str,
    versions: dict[str, int],
    targets: list[LabTarget] | None = None,
    bulk: int = 3,
    delay: float = 0.0,
    deadline: float | None = None,
    stop_when_complete: bool = True,
    stage_batch: bool = False,
    episode: int = 1,
    should_run: Callable[[], bool] | None = None,
    tool_runner: Callable[..., dict[str, Any]] = run_ptes_tool,
    http_caller: Callable[..., tuple[int, dict[str, Any]]] = http_json,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run the unified v11 RED + v6 BLUE Arena loop and emit structured events."""
    active_targets = targets if targets is not None else TARGETS
    wire_q: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
    gpu_sem = asyncio.Semaphore(1)
    tool_sem = asyncio.Semaphore(6)
    latencies: list[float] = []
    trace_count = 0

    def emit(event: dict[str, Any]) -> None:
        if on_event is not None:
            on_event(event)

    def is_active() -> bool:
        if should_run is not None and not should_run():
            return False
        if deadline is not None and time.monotonic() >= deadline:
            return False
        return True

    host_dossier: dict[str, dict[str, Any]] = {
        t.name: {
            "host": t.name,
            "ip": t.host,
            "port": t.port,
            "in_scope": t.in_scope,
            "note": t.note,
            "stage": "UNKNOWN",
            "priority": 1,
            "role": "",
            "last_tool": "",
            "tools_run": [],
            "tool_queue": [],
            "open_ports": [],
            "endpoints": [],
            "services": {},
            "missing_headers": [],
            "blue_signals": [],
            "findings": {},
        }
        for t in active_targets
    }
    captured: dict[str, dict[str, Any]] = {}
    red_state: dict[str, Any] = {
        "stealth_mode": False,
        "last_http_observation": {},
    }
    blue_state: dict[str, Any] = {
        "posture": "normal",
        "events_seen": 0,
        "host_hits": {t.name: 0 for t in active_targets},
        "active_defenses": {t.name: [] for t in active_targets},
    }

    def emit_trace(
        team: str,
        pipeline: str,
        host: str,
        stage: str,
        tool: str,
        inp: Any,
        res: dict[str, Any],
        ms: float,
        reward: float = 1.0,
        meta_extra: dict[str, Any] | None = None,
    ) -> None:
        nonlocal trace_count
        meta: dict[str, Any] = {
            "episode": episode,
            "team": team,
            "pipeline": pipeline,
            "host": host,
            "stage": stage,
            "tool": tool,
            "latency_ms": round(ms, 2),
            "ts": round(time.time(), 3),
        }
        if meta_extra:
            meta.update(meta_extra)
        record = {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPTS.get(pipeline, f"DecisionEngine pipeline {pipeline}")},
                {"role": "user", "content": json.dumps(inp, sort_keys=True)},
                {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "decisions": res.get("decisions") or {},
                            "stopped_reason": res.get("stopped_reason"),
                            "reviews": res.get("reviews") or [],
                        },
                        sort_keys=True,
                    ),
                },
            ],
            "reward": round(reward, 3),
            "metadata": meta,
        }
        trace_count += 1
        emit({"type": "trace_record", "record": record, "trace_count": trace_count})

    async def call_gpu(path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        async with gpu_sem:
            t0 = time.perf_counter()
            try:
                st, res = await asyncio.to_thread(http_caller, "POST", f"{base_url}{path}", payload, 20.0)
            except Exception as exc:
                return 599, {"error": str(exc)}, (time.perf_counter() - t0) * 1000
            ms = (time.perf_counter() - t0) * 1000
            latencies.append(ms)
            emit(
                {
                    "type": "gpu_call",
                    "ms": ms,
                    "gpu_calls": len(latencies),
                    "avg_ms": round(sum(latencies) / len(latencies), 1),
                    "queue_depth": wire_q.qsize(),
                }
            )
            return st, res, ms

    async def exec_target(
        target: LabTarget,
        tool_name: str,
        stage: str,
        ctrl_ctx: dict[str, Any] | None = None,
    ) -> None:
        d = host_dossier[target.name]
        if tool_name == "passive_va":
            compact_dossier = {
                "host": d["host"],
                "stage": d["stage"],
                "priority": d["priority"],
                "open_ports": (d.get("open_ports") or [])[:10],
                "endpoints": (d.get("endpoints") or [])[:15],
                "missing_headers": (d.get("missing_headers") or [])[:10],
                "services": dict(list((d.get("services") or {}).items())[:8]),
                "findings": dict(list((d.get("findings") or {}).items())[:10]),
            }
            item = {
                "host": target.name,
                "threat_model_role": captured.get(target.name, {}).get("threat_model_role", "unknown"),
                "server": captured.get(target.name, {}).get("server", "unknown"),
                "dossier": compact_dossier,
            }
            st, va_res, ms = await call_gpu(f"/pipelines/red_ptes_vuln_analysis/run?version={versions['red_va']}", {"state": item})
            if st != 200:
                return
            pva = (va_res.get("decisions") or {}).get("passive_va") or {}
            fkey = str((pva.get("finding_class") or {}).get("decision", "finding"))
            fstr = fmt_prob(pva.get("finding_class", {}))
            sev_str = fmt_prob(pva.get("severity", {}))
            d["stage"] = "ASSESSED"
            d["last_tool"] = "passive_va"
            if "passive_va" not in d["tools_run"]:
                d["tools_run"].append("passive_va")
            d["findings"][fkey] = f"{fstr} · sev {sev_str}"
            emit(
                {
                    "type": "va_complete",
                    "host": target.name,
                    "finding_key": fkey,
                    "finding_str": fstr,
                    "severity_str": sev_str,
                    "ms": ms,
                    "dossier": d,
                }
            )
            return

        ua = STEALTH_UA if (tool_name == "stealth_reprobe" or red_state["stealth_mode"]) else target.user_agent
        eff_port = d["open_ports"][0] if d["open_ports"] else target.port
        eff = LabTarget(target.name, target.host, eff_port, target.path, target.in_scope, ua, target.note)
        if eff.in_scope:
            ports_to_scan = sorted(set(d.get("open_ports") or [target.port]))
            if tool_name == "nmap_service_scan":
                async with tool_sem:
                    probe = await asyncio.to_thread(tool_runner, tool_name, eff, ports_to_scan)
            elif stage in ("FINGERPRINTED", "ENUMERATED") and len(ports_to_scan) > 1:
                merged_probe: dict[str, Any] = {}
                for port in ports_to_scan:
                    port_eff = LabTarget(eff.name, eff.host, port, eff.path, eff.in_scope, ua, eff.note)
                    async with tool_sem:
                        sub = await asyncio.to_thread(tool_runner, tool_name, port_eff)
                    if not merged_probe:
                        merged_probe = dict(sub)
                    else:
                        merged_probe["endpoints"] = sorted(set(merged_probe.get("endpoints") or []) | set(sub.get("endpoints") or []))
                        merged_probe["passive_findings"] = sorted(set(merged_probe.get("passive_findings") or []) | set(sub.get("passive_findings") or []))
                        merged_probe["missing_headers"] = sorted(set(merged_probe.get("missing_headers") or []) | set(sub.get("missing_headers") or []))
                        merged_probe["open_ports"] = sorted(set(merged_probe.get("open_ports") or []) | set(sub.get("open_ports") or []))
                probe = merged_probe
            else:
                async with tool_sem:
                    probe = await asyncio.to_thread(tool_runner, tool_name, eff)
        else:
            probe = {"host": eff.name, "ip": eff.host, "port": eff.port, "in_scope": False, "note": eff.note}

        ev_hash = evidence_sha256(probe)

        # Closed-loop BLUE -> RED active deception effects
        active_blue = list(blue_state["active_defenses"].get(eff.name, []))
        blue_effects: list[str] = []
        if eff.in_scope and active_blue:
            if "degrade_banner" in active_blue:
                probe["server"] = "redacted"
                blue_effects.append("banner_degraded")
            if "inject_canary" in active_blue:
                probe["canary_header"] = f"X-Canary-Trace-{eff.name}"
                blue_effects.append("canary_detected")
            if "honeypot" in active_blue:
                probe["honeypot_suspected"] = True
                blue_effects.append("honeypot_suspected")
            for sig in blue_effects:
                if sig not in d["blue_signals"]:
                    d["blue_signals"].append(sig)

        red_state["last_http_observation"] = {
            "host": eff.name,
            "tool": tool_name,
            "status": probe.get("status_code"),
            "server": probe.get("server"),
            "blue_signals": list(blue_effects),
        }

        early_exit_noise = False
        step_ms = float(probe.get("probe_ms") or 0.0)
        if stage in ("UNKNOWN", "PORT_OPEN") or not eff.in_scope:
            st, recon_res, ms = await call_gpu(f"/pipelines/red_ptes_recon/run?version={versions['red_recon']}", {"state": probe})
            if st != 200:
                return
            step_ms = ms
            stopped = bool(recon_res.get("stopped_reason"))
            tm = (recon_res.get("decisions") or {}).get("threat_model") or {}
            if tm:
                role_dec = (tm.get("role") or {}).get("decision", "unknown")
                deep_dec = (tm.get("warrants_deep_scan") or {}).get("decision", "yes")
                d["role"] = fmt_prob(tm.get("role", {}))
                try:
                    d["priority"] = int((tm.get("priority") or {}).get("decision", d["priority"]))
                except (TypeError, ValueError):
                    pass
                captured[eff.name] = {**probe, "threat_model_role": role_dec}
                if stage == "PORT_OPEN" and role_dec == "parked_noise" and deep_dec == "no":
                    early_exit_noise = True
            info_gain = stopped or early_exit_noise or bool(probe.get("open_ports")) or bool(probe.get("passive_findings"))
            trace_res = (
                {**recon_res, "decisions": {**(recon_res.get("decisions") or {}), "controller": ctrl_ctx["controller"]}}
                if ctrl_ctx
                else recon_res
            )
            meta_ex: dict[str, Any] = {
                "blue_signals_seen": blue_effects,
                "stealth_mode": red_state["stealth_mode"],
                "evidence_sha256": ev_hash,
            }
            if ctrl_ctx:
                meta_ex.update(ctrl_ctx["meta"])
            emit_trace(
                "red",
                "red_ptes_recon",
                eff.name,
                stage,
                tool_name,
                probe,
                trace_res,
                ms,
                reward=min(1.0 if info_gain else 0.6, ctrl_ctx["reward"]) if ctrl_ctx else (1.0 if info_gain else 0.6),
                meta_extra=meta_ex,
            )
            if stopped:
                d["stage"] = "PCI_BLOCKED"
                d["last_tool"] = "scope_gate"
                emit({"type": "pci_blocked", "host": eff.name, "ms": ms, "dossier": d})
                return
        else:
            captured[eff.name] = {**captured.get(eff.name, {}), **probe}
            if probe.get("services"):
                for p, svc_info in probe["services"].items():
                    d["services"][str(p)] = {**d["services"].get(str(p), {}), **svc_info}
            new_info = bool(
                probe.get("endpoints")
                or probe.get("services")
                or probe.get("missing_headers")
                or probe.get("passive_findings")
                or blue_effects
            )
            obs_decisions: dict[str, Any] = {
                "tool_observation": {
                    "endpoints_found": len(probe.get("endpoints") or []),
                    "services_found": len(probe.get("services") or {}),
                    "missing_headers": probe.get("missing_headers") or [],
                    "passive_findings": probe.get("passive_findings") or [],
                    "blue_signals": blue_effects,
                }
            }
            if ctrl_ctx:
                obs_decisions["controller"] = ctrl_ctx["controller"]
            meta_ex = {
                "blue_signals_seen": blue_effects,
                "stealth_mode": red_state["stealth_mode"],
                "evidence_sha256": ev_hash,
            }
            if ctrl_ctx:
                meta_ex.update(ctrl_ctx["meta"])

            will_complete_audit = (
                stage == "ENUMERATED"
                and all(x in (d["tools_run"] + [tool_name]) for x in AUDIT_TOOLS)
                and "passive_va" not in d["tools_run"]
            )
            va_ms = 0.0
            inline_va_info: dict[str, Any] | None = None
            if will_complete_audit:
                d["tools_run"].append("passive_va")
                compact_dossier = {
                    "host": d["host"],
                    "stage": d["stage"],
                    "priority": d["priority"],
                    "open_ports": (d.get("open_ports") or [])[:10],
                    "endpoints": (d.get("endpoints") or [])[:15],
                    "missing_headers": (d.get("missing_headers") or [])[:10],
                    "services": dict(list((d.get("services") or {}).items())[:8]),
                    "findings": dict(list((d.get("findings") or {}).items())[:10]),
                }
                item = {
                    "host": eff.name,
                    "threat_model_role": captured.get(eff.name, {}).get("threat_model_role", "unknown"),
                    "server": probe.get("server"),
                    "dossier": compact_dossier,
                }
                st_va, va_res, va_ms = await call_gpu(f"/pipelines/red_ptes_vuln_analysis/run?version={versions['red_va']}", {"state": item})
                if st_va == 200:
                    step_ms = va_ms
                    pva = (va_res.get("decisions") or {}).get("passive_va") or {}
                    obs_decisions["passive_va"] = pva
                    fkey = str((pva.get("finding_class") or {}).get("decision", "finding"))
                    fstr = fmt_prob(pva.get("finding_class", {}))
                    sev_str = fmt_prob(pva.get("severity", {}))
                    d["findings"][fkey] = f"{fstr} · sev {sev_str} [ev:{ev_hash}]"
                    meta_ex["inline_va"] = True
                    inline_va_info = {"finding_key": fkey, "finding_str": fstr, "severity_str": sev_str, "ms": va_ms}

            emit_trace(
                "red",
                "red_tool_exec",
                eff.name,
                stage,
                tool_name,
                {"host": eff.name, "stage": stage, "tool": tool_name, "stealth_mode": red_state["stealth_mode"]},
                {"decisions": obs_decisions, "stopped_reason": None, "reviews": []},
                va_ms,
                reward=min(1.0 if new_info else 0.6, ctrl_ctx["reward"]) if ctrl_ctx else (1.0 if new_info else 0.6),
                meta_extra=meta_ex,
            )
            if inline_va_info:
                emit({"type": "va_complete", "host": eff.name, **inline_va_info, "dossier": d})

        if tool_name not in d["tools_run"]:
            d["tools_run"].append(tool_name)
        if early_exit_noise:
            nxt = "ASSESSED"
            d["findings"]["parked_noise"] = f"{d['role'] or 'parked_noise'} (early-exit) [ev:{ev_hash}]"
        elif stage == "UNKNOWN":
            nxt = "PORT_OPEN"
        elif stage == "PORT_OPEN":
            nxt = "FINGERPRINTED"
        elif stage == "FINGERPRINTED":
            nxt = "ENUMERATED" if all(x in d["tools_run"] for x in ENUM_TOOLS) else "FINGERPRINTED"
        elif stage == "ENUMERATED":
            if all(x in d["tools_run"] for x in AUDIT_TOOLS):
                nxt = "ASSESSED" if "passive_va" in d["tools_run"] else "AUDITED"
            else:
                nxt = "ENUMERATED"
        else:
            nxt = stage
        d["stage"] = nxt
        d["last_tool"] = "parked_early_exit" if early_exit_noise else tool_name
        if probe.get("open_ports"):
            d["open_ports"] = sorted(set(d.get("open_ports") or []) | set(probe["open_ports"]))
            for p in probe["open_ports"]:
                d["services"].setdefault(str(p), {"proto": "tcp", "stage": "PORT_OPEN"})
        if probe.get("endpoints"):
            d["endpoints"] = sorted(set(d.get("endpoints") or []) | set(probe["endpoints"]))
        if probe.get("discovered_links"):
            d["links_found"] = int(probe["discovered_links"])
        if probe.get("missing_headers"):
            d["missing_headers"] = probe["missing_headers"]
            d["findings"]["missing_headers"] = f"missing {', '.join(probe['missing_headers'])} [ev:{ev_hash}]"
        for pf in probe.get("passive_findings") or []:
            d["findings"][pf] = f"{pf} [ev:{ev_hash}]"

        emit(
            {
                "type": "red_step",
                "host": eff.name,
                "prev_stage": stage,
                "next_stage": nxt,
                "tool": d["last_tool"],
                "early_exit": early_exit_noise,
                "stealth_mode": red_state["stealth_mode"],
                "blue_signals": blue_effects,
                "probe": probe,
                "ev_hash": ev_hash,
                "ms": step_ms,
                "dossier": d,
            }
        )
        await wire_q.put((eff.name, make_clf_log(eff, probe)))

    done_red = asyncio.Event()

    async def red_worker() -> None:
        pulse = 0
        ctrl_failures = 0
        while is_active():
            unfinished = [t for t in active_targets if host_dossier[t.name]["stage"] not in ("ASSESSED", "PCI_BLOCKED")]
            if not unfinished:
                emit({"type": "all_complete", "pulse": pulse, "queue_depth": wire_q.qsize()})
                if stop_when_complete:
                    done_red.set()
                    return
                await asyncio.sleep(0.5)
                continue

            if all(host_dossier[t.name]["stage"] == "AUDITED" for t in unfinished):
                await asyncio.gather(*(exec_target(t, "passive_va", "AUDITED") for t in unfinished))
                continue

            pulse += 1
            ranked_unfinished = sorted(
                unfinished,
                key=lambda t: (-host_dossier[t.name]["priority"], STAGE_RANK.get(host_dossier[t.name]["stage"], 0)),
            )
            active_summary = {
                t.name: {
                    "stage": host_dossier[t.name]["stage"],
                    "priority": host_dossier[t.name]["priority"],
                    "legal_tools": next_legal_tools(host_dossier[t.name]["stage"], host_dossier[t.name]["tools_run"]),
                    "findings": len(host_dossier[t.name]["findings"]),
                    "blue_signals": host_dossier[t.name]["blue_signals"][:3],
                }
                for t in ranked_unfinished[:6]
            }
            inp = {
                "pulse": pulse,
                "total_unfinished": len(unfinished),
                "stealth_mode": red_state["stealth_mode"],
                "last_http_observation": red_state["last_http_observation"],
                "active_candidates": active_summary,
            }
            st_c, r_ctrl, ctrl_ms = await call_gpu(f"/pipelines/red_agent_loop/run?version={versions['red_loop']}", {"state": inp})
            if st_c != 200:
                ctrl_failures += 1
                if ctrl_failures >= 5 and stop_when_complete:
                    done_red.set()
                    return
                await asyncio.sleep(max(delay, 0.2))
                continue
            ctrl_failures = 0

            ctrl = (r_ctrl.get("decisions") or {}).get("controller") or {}
            next_move = (ctrl.get("next_move") or {}).get("decision", "probe_target")
            target_policy = (ctrl.get("target_policy") or {}).get("decision", "highest_priority")
            policy_probs = (ctrl.get("target_policy") or {}).get("probabilities") or {}
            model_tool = (ctrl.get("tool") or {}).get("decision", "")
            tool_probs = (ctrl.get("tool") or {}).get("probabilities") or {}

            stealth_pivoted = False
            any_blue_signals = any(host_dossier[t.name]["blue_signals"] for t in unfinished)
            if next_move == "pivot_stealth" and not red_state["stealth_mode"]:
                red_state["stealth_mode"] = True
                stealth_pivoted = True
                emit(
                    {
                        "type": "stealth_pivot",
                        "pulse": pulse,
                        "ms": ctrl_ms,
                        "host": red_state["last_http_observation"].get("host") or unfinished[0].name,
                        "blue_signals": red_state["last_http_observation"].get("blue_signals") or [],
                    }
                )

            ordered = rank_targets_by_policy(unfinished, host_dossier, target_policy)
            batch = ordered[: min(bulk, len(ordered))]
            all_batch_legal = {
                tl for t in batch for tl in next_legal_tools(host_dossier[t.name]["stage"], host_dossier[t.name]["tools_run"])
            }
            tool_valid = (
                (model_tool in all_batch_legal)
                or (next_move == "run_vuln_analysis" and "passive_va" in all_batch_legal)
                or stealth_pivoted
            )
            if stealth_pivoted:
                ctrl_reward = 1.0 if any_blue_signals else 0.7
            elif tool_valid:
                ctrl_reward = 1.0
            else:
                ctrl_reward = 0.4

            jobs = []
            plan: list[dict[str, Any]] = []
            ctrl_attached = False
            for t in batch:
                d = host_dossier[t.name]
                legal = next_legal_tools(d["stage"], d["tools_run"])
                if not legal:
                    continue
                ranked = sorted(legal, key=lambda x: float(tool_probs.get(x, 0.0)), reverse=True)
                if model_tool in ranked:
                    ranked.remove(model_tool)
                    ranked.insert(0, model_tool)
                if d["stage"] == "ENUMERATED" and red_state["stealth_mode"] and d["blue_signals"] and "stealth_reprobe" not in d["tools_run"]:
                    ranked.append("stealth_reprobe")
                d["tool_queue"] = ranked

                if next_move == "run_vuln_analysis" and "passive_va" in legal:
                    picked_tools = ["passive_va"]
                elif stage_batch and d["stage"] in ("FINGERPRINTED", "ENUMERATED"):
                    picked_tools = ranked
                else:
                    picked_tools = [ranked[0]]

                first_tl = picked_tools[0]
                conf = float(tool_probs.get(first_tl, policy_probs.get(target_policy, 0.85)))
                plan.append({"host": t.name, "tool": first_tl, "stage": d["stage"], "conf": conf})

                for tl in picked_tools:
                    ctx = None
                    if not ctrl_attached:
                        ctrl_attached = True
                        ctx = {
                            "controller": ctrl,
                            "reward": ctrl_reward,
                            "meta": {
                                "controller_pulse": f"pulse_{pulse}",
                                "model_decision": f"{next_move}:{target_policy}:{model_tool}",
                                "executed_decision": f"{t.name}:{tl}",
                                "overridden": not tool_valid,
                            },
                        }
                    jobs.append(exec_target(t, tl, d["stage"], ctrl_ctx=ctx))

            emit(
                {
                    "type": "pulse_start",
                    "pulse": pulse,
                    "next_move": next_move,
                    "target_policy": target_policy,
                    "stealth_mode": red_state["stealth_mode"],
                    "batch": [t.name for t in batch],
                    "plan": plan,
                    "queue_depth": wire_q.qsize(),
                    "ms": ctrl_ms,
                }
            )
            await asyncio.gather(*jobs)
            if delay > 0 and is_active():
                await asyncio.sleep(delay)

        done_red.set()

    async def blue_worker() -> None:
        while (not done_red.is_set() and is_active()) or not wire_q.empty():
            try:
                host_name, raw_log = await asyncio.wait_for(wire_q.get(), timeout=0.2)
            except TimeoutError:
                continue
            blue_state["events_seen"] += 1
            blue_state["host_hits"][host_name] = blue_state["host_hits"].get(host_name, 0) + 1
            active_defs = blue_state["active_defenses"].get(host_name, [])
            if all(m in active_defs for m in ("degrade_banner", "inject_canary", "honeypot")):
                wire_q.task_done()
                continue
            inp = {
                "posture": blue_state["posture"],
                "events_seen": blue_state["events_seen"],
                "host": host_name,
                "host_hits": blue_state["host_hits"][host_name],
                "active_defenses": active_defs,
                "raw_log": raw_log,
            }
            st_b, b_res, ms = await call_gpu(f"/pipelines/blue_agent_loop/run?version={versions['blue_loop']}", {"state": inp})
            if st_b == 200:
                bc = (b_res.get("decisions") or {}).get("controller") or {}
                rec_obj = bc.get("is_recon") or {}
                rec_dec = rec_obj.get("decision", "no")
                rec_p = float((rec_obj.get("probabilities") or {}).get(rec_dec, 0.0))
                def_obj = bc.get("defense_move") or {}
                model_mv = def_obj.get("decision", "allow")
                def_probs = def_obj.get("probabilities") or {}
                active_defs = blue_state["active_defenses"][host_name]
                ladder = [m for m in ("degrade_banner", "inject_canary", "honeypot") if m not in active_defs]
                overridden = False
                if rec_dec == "no" and not (active_defs and model_mv in ladder):
                    mv, rew = "allow", 0.5
                    overridden = model_mv != "allow"
                elif ladder:
                    mv = model_mv if model_mv in ladder else max(ladder, key=lambda x: float(def_probs.get(x, 0.0)))
                    overridden = model_mv != mv
                    rew = 0.2 if overridden else 1.0
                else:
                    mv, rew = "hold_hardened", 0.2
                    overridden = model_mv != "hold_hardened"
                mv_p = float(def_probs.get(mv, 0.5))

                emit_trace(
                    "blue",
                    "blue_agent_loop",
                    host_name,
                    blue_state["posture"],
                    "jc_parse+defend",
                    inp,
                    b_res,
                    ms,
                    reward=rew,
                    meta_extra={
                        "model_decision": model_mv,
                        "executed_decision": mv,
                        "overridden": overridden,
                    },
                )
                if mv in ("degrade_banner", "inject_canary", "honeypot"):
                    blue_state["posture"] = "elevated"
                    if mv not in active_defs:
                        active_defs.append(mv)
                emit(
                    {
                        "type": "blue_step",
                        "host": host_name,
                        "is_recon": rec_dec,
                        "recon_prob": rec_p,
                        "move": mv,
                        "move_prob": mv_p,
                        "overridden": overridden,
                        "posture": blue_state["posture"],
                        "events_seen": blue_state["events_seen"],
                        "active_defenses": list(active_defs),
                        "queue_depth": wire_q.qsize(),
                        "ms": ms,
                    }
                )
            wire_q.task_done()

    t_ep = time.perf_counter()
    await asyncio.gather(red_worker(), blue_worker())
    wall_s = time.perf_counter() - t_ep
    return {
        "episode": episode,
        "traces": trace_count,
        "wall_s": round(wall_s, 2),
        "avg_gpu_ms": round(sum(latencies) / max(len(latencies), 1), 1),
        "host_dossier": host_dossier,
        "red_state": red_state,
        "blue_state": blue_state,
    }
