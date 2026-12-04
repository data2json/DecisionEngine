#!/usr/bin/env python3
"""Async Event-Driven Pew-Pew Cyber Range TUI — TrueColor Cyber-Ops Edition.

24-bit TrueColor `rich.live.Live` (8 Hz) dashboard powered by
`arena_core.run_arena_engine` (`v11` RED + `v6` BLUE).

Usage:
  docker compose -f docker-compose.arena.yml run --rm arena-tui --duration 300 --bulk 3 --delay 0.4
"""

from __future__ import annotations

import argparse
import asyncio
import time
from typing import Any

from arena_core import (  # noqa: F401
    AUDIT_TOOLS,
    BLUE_LOOP_DSL,
    ENUM_TOOLS,
    OFFLINE_CVE_DB,
    RED_DSL_PATH,
    RED_LOOP_DSL,
    RED_VA_DSL,
    ROOT,
    STEALTH_UA,
    TARGETS,
    LabTarget,
    fmt_prob,
    http_json,
    lookup_offline_cves,
    make_clf_log,
    next_legal_tools,
    passive_http_probe,
    register_all_arena_pipelines,
    register_dsl_pipeline,
    run_arena_engine,
    run_ptes_tool,
)
from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

PULSE_DOTS = [("●", "color(203)"), ("◉", "color(209)"), ("○", "color(240)"), ("◉", "color(209)")]
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

STAGE_PILLS = {
    "UNKNOWN": "[color(245) on color(236)] UNKNOWN [/]",
    "PORT_OPEN": "[bold color(232) on color(214)] PORT_OPEN [/]",
    "FINGERPRINTED": "[bold color(232) on color(39)] FINGERPRINT [/]",
    "ENUMERATED": "[bold color(232) on color(141)] ENUMERATED [/]",
    "AUDITED": "[bold color(232) on color(214)] AUDITED [/]",
    "ASSESSED": "[bold color(232) on color(42)] ASSESSED [/]",
    "PCI_BLOCKED": "[bold color(255) on color(196)] PCI STOP [/]",
}


def rgb_gradient_text(text: str, stops: list[tuple[int, int, int]]) -> Text:
    out = Text()
    n = max(len(text) - 1, 1)
    segs = len(stops) - 1
    for i, ch in enumerate(text):
        t = i / n
        seg = min(int(t * segs), segs - 1)
        local_t = (t * segs) - seg
        r1, g1, b1 = stops[seg]
        r2, g2, b2 = stops[seg + 1]
        r = int(r1 + (r2 - r1) * local_t)
        g = int(g1 + (g2 - g1) * local_t)
        b = int(b1 + (b2 - b1) * local_t)
        out.append(ch, style=f"bold rgb({r},{g},{b})")
    return out


def mini_bar(prob: float, width: int = 10, color: str = "color(39)") -> str:
    p = max(0.0, min(1.0, prob))
    filled = int(round(p * width))
    return f"[{color}]{'━' * filled}[/][color(236)]{'━' * (width - filled)}[/] [bold color(255)]{p * 100:.1f}%[/]"


def append_coalesced_event(feed: list[dict[str, Any]], key: str, markup: str) -> None:
    if feed and feed[-1]["key"] == key:
        feed[-1]["count"] += 1
    else:
        feed.append({"key": key, "markup": markup, "count": 1})
    if len(feed) > 40:
        del feed[:-40]


def build_layout(ui: dict[str, Any]) -> Layout:
    frame = ui["frame"]
    dot_glyph, dot_color = PULSE_DOTS[(frame // 2) % len(PULSE_DOTS)]
    spin_glyph = SPINNER[frame % len(SPINNER)]

    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="body", ratio=1),
        Layout(name="ticker", size=8),
    )
    layout["body"].split_row(
        Layout(name="red", ratio=1),
        Layout(name="range", ratio=2),
        Layout(name="blue", ratio=1),
    )

    latencies = ui["latencies_ms"]
    avg_ms = sum(latencies) / max(len(latencies), 1)
    mins, secs = divmod(max(0, ui["remaining_sec"]), 60)
    hdr_grid = Table.grid(expand=True)
    hdr_grid.add_column(justify="left")
    hdr_grid.add_column(justify="right")
    hdr_grid.add_row(
        "[bold color(255)]◆ DECISIONENGINE FP8[/] [color(238)]│[/] [bold color(39)]ASYNC RED vs. BLUE CYBER RANGE[/]",
        f"[color(42)]◷ {mins:02d}:{secs:02d} LEFT[/] [color(238)]│[/] "
        f"[color(214)]WIRE Q: {ui['queue_depth']}[/] [color(238)]│[/] "
        f"[bold color(255)]GPU: {len(latencies)}[/] [color(245)]({avg_ms:.0f}ms)[/]",
    )
    layout["header"].update(Panel(hdr_grid, box=box.ROUNDED, border_style="color(238)", padding=(0, 1)))

    red_parts: list[Any] = []
    red_parts.append(
        Text.from_markup(
            f"[color(245)]Pulses:[/] [bold color(214)]{ui['red_pulses']}[/] [color(240)](bulk×{ui['bulk_size']})[/]  "
            f"[color(245)]PCI:[/] [bold color(203)]{ui['pci_blocked']}[/]\n"
            f"[bold color(250)]Active Batch[/]\n{ui['red_last']}\n"
        )
    )
    findings_by_host: dict[str, dict[str, str]] = ui["findings_by_host"]
    total_f = sum(len(v) for v in findings_by_host.values())
    if total_f == 0:
        red_parts.append(Text.from_markup(f"[color(39)]{spin_glyph}[/] [color(245)]Accumulating passive findings...[/]"))
    else:
        tree = Tree(f"[bold color(255)]Findings[/] [bold color(39)]({total_f})[/]", guide_style="color(238)")
        active_set = ui["active_targets"]
        for host, items_map in findings_by_host.items():
            if not items_map:
                continue
            items = list(items_map.values())
            if host in active_set or host == ui["latest_finding_host"]:
                branch = tree.add(f"[bold color(255)]▾ {host}[/] [bold color(214)]({len(items)})[/]")
                for f in items[-4:]:
                    branch.add(f"[color(39)]{f}[/]")
            else:
                tree.add(f"[color(245)]▸ {host}[/] [color(214)]● {len(items)}[/]")
        red_parts.append(tree)

    layout["red"].update(
        Panel(
            Group(*red_parts),
            title="[bold color(255) on color(160)] ◈ RED [/] [color(250)]Async Bulk PTES[/]",
            title_align="left",
            border_style="color(238)",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )

    beam_strip = Text.from_markup(ui["beam_text"])
    tbl = Table(box=box.SIMPLE_HEAD, header_style="bold color(250)", border_style="color(238)", expand=True)
    tbl.add_column("Container", no_wrap=True)
    tbl.add_column("IP:Port", no_wrap=True)
    tbl.add_column("Stage", justify="center", no_wrap=True)
    tbl.add_column("Dossier / Telemetry", ratio=2)

    def sort_key(t: LabTarget) -> tuple[int, int, str]:
        is_act = 0 if t.name in ui["active_targets"] else 1
        f_cnt = len(findings_by_host.get(t.name, []))
        st = ui["host_stage"][t.name]
        st_rank = {"AUDITED": 1, "ENUMERATED": 2, "FINGERPRINTED": 3, "PORT_OPEN": 4, "UNKNOWN": 5, "PCI_BLOCKED": 6}.get(st, 6)
        return (is_act, -f_cnt, f"{st_rank}:{t.name}")

    visible_targets = [t for t in sorted(TARGETS, key=sort_key) if ui["host_stage"][t.name] != "ASSESSED"]
    if not visible_targets:
        tbl.add_row(
            "[bold color(42)]✓ ALL ASSESSED[/]",
            "[color(240)]—[/]",
            STAGE_PILLS["ASSESSED"],
            "[color(245)]All in-scope hosts collapsed into Findings panel (left)[/]",
        )
    for t in visible_targets:
        is_active = t.name in ui["active_targets"]
        st = ui["host_stage"][t.name]
        f_cnt = len(findings_by_host.get(t.name, []))
        dot = f"[{dot_color}]{dot_glyph}[/]" if is_active else "[color(240)]·[/]"
        name_cell = f"{dot} [bold color(255)]{t.name}[/]" if (is_active or st != "UNKNOWN") else f"{dot} [color(245)]{t.name}[/]"
        ip_cell = f"[color(245)]{t.host}[/][color(240)]:[/][color(250)]{t.port}[/]"
        badge = STAGE_PILLS.get(st, STAGE_PILLS["UNKNOWN"])
        if is_active:
            detail = ui["target_detail"][t.name]
        else:
            f_tag = f" [color(39)]({f_cnt}f)[/]" if f_cnt else ""
            detail = f"[color(245)]{ui['target_compact'][t.name]}[/]{f_tag}"
        tbl.add_row(name_cell, ip_cell, badge, detail)

    range_body = Layout()
    range_body.split_column(Layout(Align.left(beam_strip), size=1), Layout(tbl))
    layout["range"].update(
        Panel(
            range_body,
            title="[bold color(232) on color(214)] ⌖ FIRING RANGE [/] [color(250)]lab_ptes_vuln_lab[/]",
            title_align="left",
            border_style="color(238)",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )

    b = ui["blue_state"]
    posture_pill = "[bold color(255) on color(196)] ▲ ELEVATED [/]" if b["posture"] == "elevated" else "[bold color(232) on color(42)] ● NORMAL [/]"
    bt_lines = [
        f"[color(245)]Posture:[/]  {posture_pill}",
        "[color(240)]Policy:   Shared IP (no block/tarpit)[/]",
        f"[color(245)]Logs RX:[/]  [bold color(255)]{b['events_seen']}[/] [color(240)](jc_parse)[/]",
        f"[color(245)]Degraded:[/] [bold color(214)]{b['tarpits_triggered']}[/]  [color(245)]Canary:[/] [bold color(39)]{b['honeypots_triggered']}[/]",
        "",
        "[bold color(250)]Last Log Decision[/]",
        ui["blue_last"],
        "",
    ]
    blue_parts: list[Any] = [Text.from_markup("\n".join(bt_lines))]
    blue_by_host: dict[str, dict[str, dict[str, Any]]] = ui["blue_by_host"]
    total_b = sum(len(v) for v in blue_by_host.values())
    if total_b > 0:
        btree = Tree(f"[bold color(255)]SOC Actions[/] [bold color(39)]({total_b})[/]", guide_style="color(238)")
        for host, moves_map in blue_by_host.items():
            if not moves_map:
                continue
            if host in ui["active_targets"] or host == ui["latest_blue_host"]:
                br = btree.add(f"[bold color(255)]▾ {host}[/]")
                for mv, info in moves_map.items():
                    br.add(f"[color(39)]{mv}[/] [color(245)]({info['prob'] * 100:.1f}%)[/] [bold color(214)]×{info['count']}[/]")
            else:
                hits = sum(info["count"] for info in moves_map.values())
                btree.add(f"[color(245)]▸ {host}[/] [color(39)]● {hits}[/]")
        blue_parts.append(btree)

    layout["blue"].update(
        Panel(
            Group(*blue_parts),
            title="[bold color(255) on color(27)] ◈ BLUE [/] [color(250)]Async SOC Log Consumer[/]",
            title_align="left",
            border_style="color(238)",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )

    feed_lines: list[str] = []
    for ev in ui["event_feed"][-6:]:
        suffix = f" [bold color(39)]×{ev['count']}[/]" if ev["count"] > 1 else ""
        feed_lines.append(ev["markup"] + suffix)
    feed_body = "\n".join(feed_lines) or "[color(245)]Starting async RED & BLUE coroutines...[/]"
    layout["ticker"].update(
        Panel(
            Text.from_markup(feed_body),
            title="[bold color(250)]LIVE ASYNC EVENT FEED[/]",
            title_align="left",
            border_style="color(238)",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )
    return layout


async def run_arena(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    status, health = http_json("GET", f"{base_url}/health")
    if status != 200 or not health.get("model_ready"):
        raise SystemExit(f"DecisionEngine not ready at {base_url}: {health}")

    versions = register_all_arena_pipelines(base_url)
    deadline = time.monotonic() + args.duration
    host_stage: dict[str, str] = {t.name: "UNKNOWN" for t in TARGETS}

    ui: dict[str, Any] = {
        "frame": 0,
        "remaining_sec": args.duration,
        "queue_depth": 0,
        "red_pulses": 0,
        "bulk_size": args.bulk,
        "pci_blocked": 0,
        "active_targets": set(),
        "latest_finding_host": None,
        "latest_blue_host": None,
        "beam_text": "[bold color(203)]▎ RED BULK[/] [color(240)]──▶[/] [bold color(255)]initializing...[/]",
        "red_last": "[color(245)]Initializing...[/]",
        "blue_last": "[color(245)]Waiting for wire logs...[/]",
        "findings_by_host": {t.name: {} for t in TARGETS},
        "blue_by_host": {t.name: {} for t in TARGETS},
        "event_feed": [],
        "latencies_ms": [],
        "host_stage": host_stage,
        "blue_state": {"posture": "normal", "events_seen": 0, "honeypots_triggered": 0, "tarpits_triggered": 0},
        "target_detail": {t.name: f"[color(245)]{t.note}[/]" for t in TARGETS},
        "target_compact": {t.name: t.note for t in TARGETS},
    }

    def on_event(ev: dict[str, Any]) -> None:
        et = ev["type"]
        if et == "gpu_call":
            ui["latencies_ms"].append(ev["ms"])
            ui["queue_depth"] = ev["queue_depth"]
        elif et == "pulse_start":
            ui["red_pulses"] = ev["pulse"]
            ui["queue_depth"] = ev["queue_depth"]
            batch = ev["batch"]
            ui["active_targets"] = set(batch)
            labels = [
                f"[color(203)]●[/] [bold color(255)]{p['host']}[/][color(240)]:[/][color(39)]{p['tool']}[/]"
                for p in ev["plan"]
            ]
            ui["red_last"] = "\n".join(labels) or "[color(245)]Idle[/]"
            mode_tag = " [bold color(42)][STEALTH][/]" if ev["stealth_mode"] else ""
            targets_str = " [color(240)]·[/] ".join(f"[bold color(255)]{h}[/]" for h in batch)
            ui["beam_text"] = f"[bold color(203)]▎ RED ({ev['target_policy']})[/]{mode_tag} [color(240)]──▶[/] {targets_str}"
        elif et == "stealth_pivot":
            append_coalesced_event(
                ui["event_feed"],
                "RED:STEALTH_PIVOT",
                f"[bold color(232) on color(42)] PIVOT [/] [bold color(255)]{ev['host']}[/] [color(42)]➔ STEALTH Chrome UA (blue_signals)[/] [color(240)]{ev['ms']:.0f}ms[/]",
            )
        elif et == "pci_blocked":
            host = ev["host"]
            ui["pci_blocked"] += 1
            host_stage[host] = "PCI_BLOCKED"
            ui["target_detail"][host] = "[bold color(203)]PCI Scope Gate (0 packets)[/]"
            ui["target_compact"][host] = "PCI Scope Gate"
            append_coalesced_event(
                ui["event_feed"],
                f"RED:PCI:{host}",
                f"[bold color(232) on color(203)] RED  [/] [bold color(255)]{host}[/] [bold color(255) on color(196)] PCI STOP GATE [/] [color(240)]0 pkts · {ev['ms']:.1f}ms[/]",
            )
        elif et == "red_step":
            host = ev["host"]
            d = ev["dossier"]
            host_stage[host] = ev["next_stage"]
            for fk, fv in (d.get("findings") or {}).items():
                ui["findings_by_host"][host][fk] = fv
                ui["latest_finding_host"] = host
            role_str = d.get("role") or d.get("note", "")
            ui["target_detail"][host] = f"[color(255)]{role_str}[/] [color(39)]{ev['tool']}[/]"
            ui["target_compact"][host] = role_str
            append_coalesced_event(
                ui["event_feed"],
                f"RED:{host}:{ev['tool']}",
                f"[bold color(232) on color(203)] RED  [/] [bold color(255)]{host}[/] [color(245)]{ev['prev_stage']}[/] [color(214)]➔[/] [bold color(214)]{ev['next_stage']}[/] [color(203)]{ev['tool']}[/] [color(240)]{ev['ms']:.0f}ms[/]",
            )
        elif et == "va_complete":
            host = ev["host"]
            host_stage[host] = "ASSESSED"
            f_entry = f"{ev['finding_str']} (sev {ev['severity_str']})"
            ui["findings_by_host"][host][ev["finding_key"]] = f_entry
            ui["latest_finding_host"] = host
            ui["target_detail"][host] = f"[color(42)]{ev['finding_str']}[/] [color(245)]sev {ev['severity_str']}[/]"
            ui["target_compact"][host] = ev["finding_str"]
            append_coalesced_event(
                ui["event_feed"],
                f"RED:VA:{host}",
                f"[bold color(232) on color(203)] RED  [/] [bold color(255)]{host}[/] [color(245)]MAPPED[/] [color(214)]➔[/] [bold color(42)]ASSESSED[/] [color(39)]{ev['finding_str']}[/] [color(240)]{ev['ms']:.0f}ms[/]",
            )
        elif et == "blue_step":
            b = ui["blue_state"]
            host = ev["host"]
            mv = ev["move"]
            b["events_seen"] = ev["events_seen"]
            b["posture"] = ev["posture"]
            if mv in ("inject_canary", "honeypot"):
                b["honeypots_triggered"] += 1
            elif mv == "degrade_banner":
                b["tarpits_triggered"] += 1
            ui["latest_blue_host"] = host
            ui["queue_depth"] = ev["queue_depth"]
            slot = ui["blue_by_host"][host].get(mv)
            ui["blue_by_host"][host][mv] = {"count": (slot["count"] + 1) if slot else 1, "prob": ev["move_prob"]}
            ui["blue_last"] = (
                f"[color(245)]Host:[/]  [bold color(255)]{host}[/]\n"
                f"[color(245)]Recon:[/] {ev['is_recon']} {mini_bar(ev['recon_prob'], 8, 'color(214)')}\n"
                f"[color(245)]Move:[/]  {mv} {mini_bar(ev['move_prob'], 8, 'color(39)')}"
            )
            append_coalesced_event(
                ui["event_feed"],
                f"BLUE:{host}:{mv}",
                f"[bold color(232) on color(39)] BLUE [/] [bold color(255)]{host}[/] [color(39)]➔ {mv}[/] [color(240)]{ev['ms']:.0f}ms · q={ev['queue_depth']}[/]",
            )
        elif et == "all_complete":
            ui["active_targets"] = set()
            ui["queue_depth"] = ev["queue_depth"]
            ui["beam_text"] = "[bold color(42)]✓ PTES PHASES 1–4 COMPLETE[/] [color(240)]──▶[/] [color(250)]All in-scope hosts collapsed into Findings[/]"
            ui["red_last"] = "[bold color(42)]All hosts ASSESSED[/]"

    console = Console(color_system="256", legacy_windows=False, safe_box=False)
    with Live(build_layout(ui), console=console, refresh_per_second=8, screen=False) as live:
        async def tui_pulse_task() -> None:
            while time.monotonic() < deadline:
                ui["frame"] += 1
                ui["remaining_sec"] = max(0, int(deadline - time.monotonic()))
                live.update(build_layout(ui))
                await asyncio.sleep(0.125)

        await asyncio.gather(
            run_arena_engine(
                base_url=base_url,
                versions=versions,
                targets=TARGETS,
                bulk=args.bulk,
                delay=args.delay,
                deadline=deadline,
                stop_when_complete=False,
                stage_batch=False,
                on_event=on_event,
            ),
            tui_pulse_task(),
        )
        ui["remaining_sec"] = 0
        live.update(build_layout(ui))


def main() -> None:
    parser = argparse.ArgumentParser(description="Async Event-Driven Pew-Pew Red vs. Blue TUI")
    parser.add_argument("--url", default="http://localhost:8000", help="DecisionEngine API base URL")
    parser.add_argument("--duration", type=int, default=300, help="Total run duration in seconds (default: 300)")
    parser.add_argument("--bulk", type=int, default=3, help="Concurrent targets per RED bulk pulse (default: 3)")
    parser.add_argument("--delay", type=float, default=0.4, help="Seconds between RED bulk pulses")
    args = parser.parse_args()
    asyncio.run(run_arena(args))


if __name__ == "__main__":
    main()
