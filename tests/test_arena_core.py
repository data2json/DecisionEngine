"""End-to-end unit tests for the shared Arena engine (`scripts/arena_core.py`)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_arena_core_closed_loop_and_web_state() -> None:
    import arena_core
    import arena_web

    def fake_tool(tool_name: str, target: arena_core.LabTarget, open_ports: list[int] | None = None) -> dict[str, Any]:
        return {
            "host": target.name,
            "ip": target.host,
            "port": target.port,
            "path": "/",
            "in_scope": target.in_scope,
            "probe_tool": tool_name,
            "open_ports": [target.port],
            "status_code": 404 if "parked" in target.name else 200,
            "bytes": 128,
            "server": "nginx/1.24",
            "endpoints": ["/openapi.json"] if "api" in target.name else ["/login"],
            "passive_findings": ["api spec /openapi.json"] if "api" in target.name else ["banner server: nginx/1.24"],
            "missing_headers": ["content-security-policy"],
            "probe_ms": 1.0,
        }

    def fake_http(method: str, url: str, payload: dict[str, Any] | None = None, timeout: float = 20.0) -> tuple[int, dict[str, Any]]:
        st = (payload or {}).get("state", {})
        if "red_ptes_recon" in url:
            if not st.get("in_scope", True):
                return 200, {"decisions": {}, "stopped_reason": "pci_blocked", "reviews": []}
            is_parked = st.get("status_code") == 404
            role = "parked_noise" if is_parked else ("api_service" if "api" in st.get("host", "") else "auth_identity")
            deep = "no" if is_parked else "yes"
            return 200, {
                "decisions": {
                    "threat_model": {
                        "role": {"decision": role, "probabilities": {role: 0.98}},
                        "priority": {"decision": "0" if is_parked else "3", "probabilities": {"3": 0.9}},
                        "warrants_deep_scan": {"decision": deep, "probabilities": {deep: 0.95}},
                    }
                },
                "stopped_reason": None,
                "reviews": [],
            }
        if "red_agent_loop" in url:
            cands = st.get("active_candidates", {})
            has_sig = any(v.get("blue_signals") for v in cands.values()) or bool(
                (st.get("last_http_observation") or {}).get("blue_signals")
            )
            mv = "pivot_stealth" if (has_sig and not st.get("stealth_mode")) else "probe_target"
            first_legal = next((v["legal_tools"][0] for v in cands.values() if v.get("legal_tools")), "naabu_ports")
            return 200, {
                "decisions": {
                    "controller": {
                        "next_move": {"decision": mv, "probabilities": {mv: 0.96}},
                        "target_policy": {"decision": "highest_priority", "probabilities": {"highest_priority": 0.92}},
                        "tool": {"decision": first_legal, "probabilities": {first_legal: 0.91}},
                    }
                }
            }
        if "red_ptes_vuln_analysis" in url:
            return 200, {
                "decisions": {
                    "passive_va": {
                        "finding_class": {"decision": "exposed_api_surface", "probabilities": {"exposed_api_surface": 0.97}},
                        "severity": {"decision": "3", "probabilities": {"3": 0.91}},
                    }
                }
            }
        if "blue_agent_loop" in url:
            is_parked = "404" in st.get("raw_log", "") and "HealthCheck" in st.get("raw_log", "")
            if is_parked:
                return 200, {
                    "decisions": {
                        "controller": {
                            "is_recon": {"decision": "no", "probabilities": {"no": 0.94}},
                            "defense_move": {"decision": "allow", "probabilities": {"allow": 0.96}},
                        }
                    }
                }
            defs = st.get("active_defenses") or []
            nxt = [m for m in ("degrade_banner", "inject_canary", "honeypot") if m not in defs]
            mv = nxt[0] if nxt else "hold_hardened"
            return 200, {
                "decisions": {
                    "controller": {
                        "is_recon": {"decision": "yes", "probabilities": {"yes": 0.97}},
                        "defense_move": {"decision": mv, "probabilities": {mv: 0.93}},
                    }
                }
            }
        return 404, {}

    rt = arena_web.ArenaRuntime()
    rt.deadline = 1e12
    events_seen: set[str] = set()
    traces: list[dict[str, Any]] = []

    def hook(ev: dict[str, Any]) -> None:
        events_seen.add(ev["type"])
        rt._handle_event(ev)
        if ev["type"] == "trace_record":
            traces.append(ev["record"])

    asyncio.run(
        arena_core.run_arena_engine(
            base_url="http://mock:8000",
            versions={"red_recon": 2, "red_va": 2, "red_loop": 11, "blue_loop": 6},
            targets=arena_core.TARGETS,
            bulk=8,
            delay=0.0,
            stop_when_complete=True,
            stage_batch=True,
            tool_runner=fake_tool,
            http_caller=fake_http,
            on_event=hook,
        )
    )

    assert "stealth_pivot" in events_seen
    assert rt.state["pci_blocked"] == 1
    assert rt.state["stealth_mode"] is True
    assert rt.state["host_dossier"]["corp-parked"]["last_tool"] == "parked_early_exit"
    assert len(traces) == 65
    for t in arena_core.TARGETS:
        expected = "PCI_BLOCKED" if not t.in_scope else "ASSESSED"
        assert rt.state["host_dossier"][t.name]["stage"] == expected
