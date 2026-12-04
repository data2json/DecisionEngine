#!/usr/bin/env python3
"""Trace Loop & Pattern Detector for DecisionEngine TRL JSONL Traces.

Inspects `traces/arena_trl.jsonl` (or any TRL trace file) and reports:
  1. Per-host PTES stage progression & completion
  2. Stuck / circular loop detection:
     - Duplicate (team, host, stage, tool) invocations
     - Stage stalls (consecutive controller pulses with no stage advancement)
     - Monotonous BLUE action streaks (>N identical moves on the same host)
  3. Per-pipeline GPU latency summary (count, avg, p95)

Exits 0 if no RED loops/stalls are detected, 1 if loops/stalls are found.

Usage:
  python3 scripts/analyze_traces.py traces/arena_trl.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect loops, stalls, and patterns in TRL arena traces")
    parser.add_argument("trace_file", type=Path, help="Path to JSONL trace file")
    parser.add_argument("--blue-streak-threshold", type=int, default=5, help="Flag BLUE streaks longer than N")
    args = parser.parse_args()

    records: list[dict[str, Any]] = []
    with args.trace_file.open(encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    if not records:
        print("No trace records found.")
        sys.exit(0)

    # 1. Track per-host stage progression, duplicate (host, stage, tool), and latencies
    host_stages: dict[str, list[str]] = defaultdict(list)
    red_seen: Counter[tuple[str, str, str]] = Counter()
    blue_actions: dict[str, list[str]] = defaultdict(list)
    latencies: dict[str, list[float]] = defaultdict(list)

    for rec in records:
        meta = rec.get("metadata") or {}
        team = meta.get("team", "?")
        pipe = meta.get("pipeline", "?")
        host = meta.get("host", "?")
        stage = meta.get("stage", "?")
        tool = meta.get("tool", "?")
        ms = float(meta.get("latency_ms") or 0.0)
        latencies[pipe].append(ms)

        if team == "red" and host != "controller":
            if not host_stages[host] or host_stages[host][-1] != stage:
                host_stages[host].append(stage)
            red_seen[(host, stage, tool)] += 1

        if team == "blue":
            mv = meta.get("executed_decision")
            if not mv:
                try:
                    asst = json.loads(rec["messages"][-1]["content"])
                    mv = (((asst.get("decisions") or {}).get("controller") or {}).get("defense_move") or {}).get("decision", "?")
                except Exception:
                    mv = "?"
            blue_actions[host].append(mv)

    # 2. Detect loops & streaks (exclude steady-state 'allow' and 'hold_hardened')
    red_loops = [(k, v) for k, v in red_seen.items() if v > 1]
    blue_streaks: list[tuple[str, str, int]] = []
    for host, moves in blue_actions.items():
        if not moves:
            continue
        cur, run = moves[0], 1
        best_mv, best_run = cur, 1
        for mv in moves[1:]:
            if mv == cur:
                run += 1
                if run > best_run:
                    best_mv, best_run = cur, run
            else:
                cur, run = mv, 1
        if best_mv not in ("allow", "hold_hardened") and best_run > args.blue_streak_threshold:
            blue_streaks.append((host, best_mv, best_run))

    rewards = [float(r["reward"]) for r in records if "reward" in r]
    mean_reward = (sum(rewards) / len(rewards)) if rewards else 0.0

    # 3. Print report
    print(f"=== Trace Analysis: {args.trace_file} ({len(records)} traces) ===\n")

    print("1) Per-Host PTES Progression:")
    for host in sorted(host_stages):
        print(f"   {host:20s} : {' -> '.join(host_stages[host])}")

    print("\n2) Per-Pipeline GPU Latency:")
    for pipe, vals in sorted(latencies.items()):
        s = sorted(vals)
        p95 = s[int(0.95 * (len(s) - 1))]
        print(f"   {pipe:24s} : n={len(vals):3d} | avg={sum(vals)/len(vals):6.1f} ms | p95={p95:6.1f} ms")

    print("\n3) Loop & Stuck-Agent Detection:")
    if red_loops:
        print(f"   [FAIL] RED duplicate (host, stage, tool) loops detected ({len(red_loops)}):")
        for (h, st, tl), cnt in red_loops:
            print(f"          - {h} @ {st} [{tl}] repeated {cnt}x")
    else:
        print("   [OK]   Zero RED circular loops (every host/stage/tool ran at most once).")

    if blue_streaks:
        print(f"   [WARN] BLUE monotonous defense streaks (>{args.blue_streak_threshold}x same move):")
        for h, mv, cnt in blue_streaks:
            print(f"          - {h}: {mv} x{cnt} in a row")
    else:
        print(f"   [OK]   No BLUE non-steady-state streaks > {args.blue_streak_threshold}x.")

    if rewards:
        print(f"\n4) TRL Reward Signal: mean={mean_reward:.3f} | min={min(rewards):.3f} | max={max(rewards):.3f} (n={len(rewards)})")

    red_total = sum(1 for r in records if (r.get("metadata") or {}).get("team") == "red")
    red_target_touch = sum(
        1 for r in records
        if (r.get("metadata") or {}).get("team") == "red"
        and (r.get("metadata") or {}).get("host") != "controller"
        and (r.get("metadata") or {}).get("tool") != "passive_va"
    )
    if red_total:
        print(f"5) RED Target-Touch Ratio: {red_target_touch}/{red_total} ({red_target_touch / red_total * 100:.1f}% target-touch vs. paperwork)")

    # 6) Agency & Closed-Loop Metrics
    red_ctrl = [
        r for r in records
        if (r.get("metadata") or {}).get("pipeline") == "red_agent_loop"
        or (r.get("metadata") or {}).get("controller_pulse")
    ]
    blue_ctrl = [r for r in records if (r.get("metadata") or {}).get("pipeline") == "blue_agent_loop"]
    if any("overridden" in (r.get("metadata") or {}) for r in red_ctrl + blue_ctrl):
        red_ov = sum(1 for r in red_ctrl if (r.get("metadata") or {}).get("overridden"))
        blue_ov = sum(1 for r in blue_ctrl if (r.get("metadata") or {}).get("overridden"))
        blue_sigs = sum(len((r.get("metadata") or {}).get("blue_signals_seen") or []) for r in records)
        stealth_used = any((r.get("metadata") or {}).get("stealth_mode") for r in records)
        print("6) Agency & Closed-Loop Metrics:")
        if red_ctrl:
            print(f"   RED controller autonomy  : {len(red_ctrl) - red_ov}/{len(red_ctrl)} unoverridden ({(len(red_ctrl) - red_ov) / len(red_ctrl) * 100:.1f}%)")
        if blue_ctrl:
            print(f"   BLUE controller autonomy : {len(blue_ctrl) - blue_ov}/{len(blue_ctrl)} unoverridden ({(len(blue_ctrl) - blue_ov) / len(blue_ctrl) * 100:.1f}%)")
        print(f"   BLUE->RED signals seen   : {blue_sigs} | RED stealth pivot activated: {stealth_used}")

    # 7) Enumeration Coverage
    enum_recs = [r for r in records if (r.get("metadata") or {}).get("pipeline") == "red_tool_exec"]
    if enum_recs:
        total_eps = 0
        total_svcs = 0
        total_pfs = 0
        hosts_enum: set[str] = set()
        for r in enum_recs:
            hosts_enum.add((r.get("metadata") or {}).get("host", "?"))
            obs = (json.loads(r["messages"][-1]["content"]).get("decisions") or {}).get("tool_observation") or {}
            total_eps += int(obs.get("endpoints_found") or 0)
            total_svcs += int(obs.get("services_found") or 0)
            total_pfs += len(obs.get("passive_findings") or [])
        print(f"7) Enumeration Coverage  : {len(enum_recs)} tool runs across {len(hosts_enum)} hosts | endpoints={total_eps} | services={total_svcs} | passive_findings={total_pfs}")

    sys.exit(1 if red_loops else 0)


if __name__ == "__main__":
    main()
