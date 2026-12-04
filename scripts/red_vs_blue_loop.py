#!/usr/bin/env python3
"""Self-Recursive Red vs. Blue State-Loop Arena — DecisionEngine FP8 Demo.

Both RED and BLUE are autonomous state-machine loops whose own evolving state
is fed back into DecisionEngine on every tick. Neither agent has a hardcoded
script of actions — DecisionEngine's calibrated choices drive every transition:

  - RED  (`red_agent_loop` v1 + `red_ptes_recon` v2):
      Decides `probe_next_target | backoff_wait | pivot_stealth | escalate_and_halt`
      from its own state (`targets_remaining`, `last_blue_signal`, `stealth_mode`,
      `cooldown_sec`, `budget_remaining`).
  - BLUE (`blue_agent_loop` v1):
      Parses live HTTP CLF logs with `jc_parse`, decides `allow | tarpit |
      honeypot | alert_soc` from its own evolving SOC `posture` + history, and
      feeds its defense signal back onto the wire for RED's next tick.

Usage:
  uv run --with rich python scripts/red_vs_blue_loop.py --auto
  uv run --with rich python scripts/red_vs_blue_loop.py          # stage mode (Enter per tick)
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from red_vs_blue_arena import (
    LabTarget,
    RED_DSL_PATH,
    TARGETS,
    fmt_prob,
    http_json,
    make_clf_log,
    passive_http_probe,
    register_dsl_pipeline,
)

ROOT = Path(__file__).resolve().parents[1]
RED_LOOP_DSL = ROOT / "examples" / "dsl" / "11_red_agent_loop.de"
BLUE_LOOP_DSL = ROOT / "examples" / "dsl" / "12_blue_agent_loop.de"
RED_VA_DSL = ROOT / "examples" / "dsl" / "13_red_ptes_vuln_analysis.de"

STEALTH_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def main() -> None:
    parser = argparse.ArgumentParser(description="Self-Recursive Red vs. Blue State-Loop Arena")
    parser.add_argument("--url", default="http://localhost:8000", help="DecisionEngine API base URL")
    parser.add_argument("--max-ticks", type=int, default=12, help="Safety cap on recursive loop ticks")
    parser.add_argument("--auto", action="store_true", help="Run automatically without pausing")
    parser.add_argument("--delay", type=float, default=0.3, help="Seconds between ticks in --auto mode")
    args = parser.parse_args()

    console = Console()
    base_url = args.url.rstrip("/")

    status, health = http_json("GET", f"{base_url}/health")
    if status != 200 or not health.get("model_ready"):
        raise SystemExit(f"DecisionEngine not ready at {base_url}: {health}")

    _, red_recon_v = register_dsl_pipeline(base_url, RED_DSL_PATH)
    _, red_va_v = register_dsl_pipeline(base_url, RED_VA_DSL)
    red_loop_s, red_loop_v = register_dsl_pipeline(base_url, RED_LOOP_DSL)
    blue_loop_s, blue_loop_v = register_dsl_pipeline(base_url, BLUE_LOOP_DSL)

    console.print(
        Panel(
            f"[bold white]DecisionEngine FP8 · Self-Recursive Red vs. Blue State Loops[/bold white]\n"
            f"[dim]API: {base_url} | RTX 4090 FP8 | RED: {red_loop_s} | BLUE: {blue_loop_s}[/dim]",
            border_style="bright_magenta",
            box=box.DOUBLE,
        )
    )

    queue: list[LabTarget] = list(TARGETS)
    va_queue: list[dict[str, Any]] = []
    va_findings: list[str] = []
    red_state: dict[str, Any] = {
        "tick": 0,
        "ptes_phase": "1-3_recon_threat_model",
        "targets_remaining": len(queue),
        "vuln_analysis_remaining": 0,
        "discovered_count": 0,
        "pci_blocked_count": 0,
        "stealth_mode": False,
        "cooldown_sec": 0,
        "last_blue_signal": "none",
        "budget_remaining": args.max_ticks,
    }
    blue_state: dict[str, Any] = {
        "posture": "normal",
        "events_seen": 0,
        "honeypots_triggered": 0,
        "tarpits_triggered": 0,
        "soc_pages": 0,
    }

    latencies_ms: list[float] = []
    moves_log: list[str] = []

    for tick in range(1, args.max_ticks + 1):
        red_state["tick"] = tick
        red_state["targets_remaining"] = len(queue)
        red_state["vuln_analysis_remaining"] = len(va_queue)
        red_state["ptes_phase"] = (
            "1-3_recon_threat_model"
            if queue
            else ("4_passive_vuln_analysis" if va_queue else "complete_pre_exploitation")
        )
        red_state["budget_remaining"] = args.max_ticks - tick + 1

        # 1. RED recursive controller decides its next move from its own state
        t0 = time.perf_counter()
        r_st, r_ctrl = http_json(
            "POST",
            f"{base_url}/pipelines/red_agent_loop/run?version={red_loop_v}",
            {"state": red_state},
        )
        r_ctrl_ms = (time.perf_counter() - t0) * 1000
        if r_st != 200:
            raise RuntimeError(f"RED loop failed: HTTP {r_st} {r_ctrl}")
        latencies_ms.append(r_ctrl_ms)

        ctrl = (r_ctrl.get("decisions") or {}).get("controller") or {}
        move = (ctrl.get("next_move") or {}).get("decision", "escalate_and_halt")
        moves_log.append(f"T{tick}:RED={move}")

        red_text = Text()
        red_text.append(f"State:  targets={len(queue)} stealth={red_state['stealth_mode']} last_blue={red_state['last_blue_signal']}\n", style="dim")
        red_text.append(f"Choice: {fmt_prob(ctrl.get('next_move', {}))}\n", style="bold yellow")
        red_text.append(f"Risk:   {fmt_prob(ctrl.get('high_risk_move', {}))}\n", style="magenta")

        blue_text = Text()
        blue_text.append(f"Posture: {blue_state['posture']} | seen={blue_state['events_seen']}\n", style="dim")

        wire_log: str | None = None

        # 2. Execute RED's chosen move
        if move in ("escalate_and_halt", "halt_complete", "halt_pre_exploitation") or (
            move == "probe_next_target" and not queue and not va_queue
        ):
            red_text.append("\n[PTES STOP BEFORE PHASE 5] Phases 1-4 complete — Pre-Exploitation Report ready.\n", style="bold green")
            blue_text.append("\nNo new wire traffic — BLUE holds posture.\n", style="dim")
            console.print(
                Columns(
                    [
                        Panel(red_text, title=f"[bold red]RED Loop · Tick {tick}[/bold red]", border_style="red", box=box.ROUNDED),
                        Panel(blue_text, title=f"[bold blue]BLUE Loop · Tick {tick}[/bold blue]", border_style="blue", box=box.ROUNDED),
                    ],
                    equal=True,
                    expand=True,
                )
            )
            break

        elif move == "pivot_stealth":
            red_state["stealth_mode"] = True
            red_state["last_blue_signal"] = "evaded_stealth"
            red_text.append("\n[ADAPT] Rotated User-Agent to browser stealth profile.\n", style="bold cyan")
            blue_text.append("\nNo packets on wire this tick (RED adapting).\n", style="dim")

        elif move == "backoff_wait":
            red_state["cooldown_sec"] = max(2, red_state["cooldown_sec"] * 2)
            red_state["last_blue_signal"] = "cooled_down"
            red_text.append(f"\n[BACKOFF] Exponential backoff -> {red_state['cooldown_sec']}s cooldown.\n", style="bold cyan")
            blue_text.append("\nNo packets on wire this tick (RED backing off).\n", style="dim")

        elif move == "run_vuln_analysis" and va_queue:
            item = va_queue.pop(0)
            t_va = time.perf_counter()
            _, va_res = http_json(
                "POST",
                f"{base_url}/pipelines/red_ptes_vuln_analysis/run?version={red_va_v}",
                {"state": item},
            )
            va_ms = (time.perf_counter() - t_va) * 1000
            latencies_ms.append(va_ms)
            pva = (va_res.get("decisions") or {}).get("passive_va") or {}
            finding = fmt_prob(pva.get("finding_class", {}))
            sev = fmt_prob(pva.get("severity", {}))
            va_findings.append(f"{item['host']}: {finding} (sev {sev})")
            red_text.append(
                f"\n[PTES Phase 4 · Passive VA] {item['host']}\n"
                f"Finding: {finding} | Severity: {sev} ({va_ms:.1f} ms)\n",
                style="bold cyan",
            )
            blue_text.append("\nZero wire traffic (passive offline analysis of captured headers).\n", style="dim")

        elif move == "probe_next_target":
            target = queue.pop(0)
            ua = STEALTH_UA if red_state["stealth_mode"] else target.user_agent
            eff_target = LabTarget(
                name=target.name,
                host=target.host,
                port=target.port,
                path=target.path,
                in_scope=target.in_scope,
                user_agent=ua,
                note=target.note,
            )
            probe = (
                passive_http_probe(eff_target)
                if eff_target.in_scope
                else {"host": eff_target.name, "ip": eff_target.host, "port": eff_target.port, "in_scope": False, "note": eff_target.note}
            )
            t1 = time.perf_counter()
            _, recon_res = http_json(
                "POST",
                f"{base_url}/pipelines/red_ptes_recon/run?version={red_recon_v}",
                {"state": probe},
            )
            recon_ms = (time.perf_counter() - t1) * 1000
            latencies_ms.append(recon_ms)

            if recon_res.get("stopped_reason"):
                red_state["pci_blocked_count"] += 1
                red_state["last_blue_signal"] = "none"
                red_text.append(f"\nTarget: {eff_target.name} -> [PCI STOP GATE] 0 packets ({recon_ms:.1f} ms)\n", style="bold red")
                blue_text.append("\nZero packets hit the wire (RED scope gate).\n", style="green")
            else:
                red_state["discovered_count"] += 1
                tm = (recon_res.get("decisions") or {}).get("threat_model") or {}
                role_dec = (tm.get("role") or {}).get("decision", "unknown")
                if role_dec != "parked_noise":
                    va_queue.append({**probe, "threat_model_role": role_dec})
                red_text.append(
                    f"\nTarget: {eff_target.name} ({'stealth' if red_state['stealth_mode'] else 'scanner'})\n"
                    f"Role:   {fmt_prob(tm.get('role', {}))} | P={fmt_prob(tm.get('priority', {}))} ({recon_ms:.1f} ms)\n",
                    style="cyan",
                )
                wire_log = make_clf_log(eff_target, probe)

        # 3. If a packet hit the wire, BLUE's recursive controller decides its defense & posture
        if wire_log is not None:
            blue_state["events_seen"] += 1
            t2 = time.perf_counter()
            b_st, b_res = http_json(
                "POST",
                f"{base_url}/pipelines/blue_agent_loop/run?version={blue_loop_v}",
                {"state": {**blue_state, "raw_log": wire_log}},
            )
            b_ms = (time.perf_counter() - t2) * 1000
            if b_st != 200:
                raise RuntimeError(f"BLUE loop failed: HTTP {b_st} {b_res}")
            latencies_ms.append(b_ms)

            b_ctrl = (b_res.get("decisions") or {}).get("controller") or {}
            b_move = (b_ctrl.get("defense_move") or {}).get("decision", "allow")
            moves_log[-1] += f" | BLUE={b_move}"

            red_state["last_blue_signal"] = b_move
            if b_move == "honeypot":
                blue_state["honeypots_triggered"] += 1
                blue_state["posture"] = "elevated"
            elif b_move == "degrade_banner":
                blue_state["tarpits_triggered"] += 1
                blue_state["posture"] = "elevated"
            elif b_move == "alert_soc":
                blue_state["soc_pages"] += 1
                blue_state["posture"] = "high_alert"

            blue_text.append(f"Is Recon: {fmt_prob(b_ctrl.get('is_recon', {}))}\n", style="yellow")
            blue_text.append(f"Defense:  {fmt_prob(b_ctrl.get('defense_move', {}))}\n", style="bold magenta")
            blue_text.append(f"Next Posture: {blue_state['posture']} ({b_ms:.1f} ms)\n", style="dim")

        red_text.append(f"Controller MS: {r_ctrl_ms:.1f} ms", style="dim")
        console.print(
            Columns(
                [
                    Panel(red_text, title=f"[bold red]RED Loop · Tick {tick}[/bold red]", border_style="red", box=box.ROUNDED),
                    Panel(blue_text, title=f"[bold blue]BLUE Loop · Tick {tick}[/bold blue]", border_style="blue", box=box.ROUNDED),
                ],
                equal=True,
                expand=True,
            )
        )

        if args.auto:
            time.sleep(args.delay)
        else:
            console.input("[dim]Press Enter for next tick...[/dim]")

    avg_ms = sum(latencies_ms) / max(len(latencies_ms), 1)
    board = Table(title="Self-Recursive Arena Summary — RTX 4090 FP8", box=box.SIMPLE_HEAVY)
    board.add_column("Metric", style="bold")
    board.add_column("Value", justify="right", style="cyan")
    board.add_row("Total Ticks", str(red_state["tick"]))
    board.add_row("RED Targets Discovered", str(red_state["discovered_count"]))
    board.add_row("RED PCI Scope Blocks (Phase 1)", str(red_state["pci_blocked_count"]))
    board.add_row("RED Phase 4 Passive VA Findings", str(len(va_findings)))
    board.add_row("RED Stealth Mode Activated", str(red_state["stealth_mode"]))
    board.add_row("BLUE Final Posture", str(blue_state["posture"]))
    board.add_row("BLUE Honeypots / Degraded Banners", f"{blue_state['honeypots_triggered']} / {blue_state['tarpits_triggered']}")
    board.add_row("Total GPU Pipeline Calls", str(len(latencies_ms)))
    board.add_row("Avg Pipeline Latency", f"{avg_ms:.1f} ms")
    console.print(board)


if __name__ == "__main__":
    main()
