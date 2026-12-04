#!/usr/bin/env python3
"""Headless TRL Conversation Trace Generator for DecisionEngine Red vs. Blue Arena.

Runs the shared `arena_core` 5-stage non-repeating PTES FSM (`v11` RED) +
SOC Defender (`v6` BLUE) against the live `ptes-lab-*` Docker firing range with
zero UI/sleep overhead, writing HuggingFace TRL-compatible `messages` JSONL
traces to disk.

Usage:
  uv run python scripts/arena_trace_gen.py --episodes 1 --out traces/arena_trl.jsonl
  docker compose -f docker-compose.arena.yml run --rm --entrypoint python arena-tui scripts/arena_trace_gen.py --url http://api:8000 --episodes 1 --out /app/traces/arena_trl.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from arena_core import (
    TARGETS,
    LabTarget,
    http_json,
    register_all_arena_pipelines,
    run_arena_engine,
)


async def run_episode(
    ep: int,
    base_url: str,
    versions: dict[str, int],
    bulk: int,
    out_fp: Any,
    targets: list[LabTarget] | None = None,
) -> dict[str, Any]:
    def on_event(ev: dict[str, Any]) -> None:
        if ev.get("type") == "trace_record":
            out_fp.write(json.dumps(ev["record"]) + "\n")
            out_fp.flush()

    res = await run_arena_engine(
        base_url=base_url,
        versions=versions,
        targets=targets,
        bulk=bulk,
        delay=0.0,
        stop_when_complete=True,
        stage_batch=True,
        episode=ep,
        on_event=on_event,
    )
    return {
        "episode": res["episode"],
        "traces": res["traces"],
        "wall_s": res["wall_s"],
        "avg_gpu_ms": res["avg_gpu_ms"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Headless TRL Conversation Trace Generator")
    parser.add_argument("--url", default="http://localhost:8000", help="DecisionEngine API base URL")
    parser.add_argument("--episodes", type=int, default=1, help="Number of full PTES episodes to record")
    parser.add_argument("--bulk", type=int, default=8, help="Concurrent targets per RED bulk batch")
    parser.add_argument("--out", default="traces/arena_trl.jsonl", help="Output JSONL path")
    parser.add_argument("--targets-json", type=Path, default=None, help="Optional JSON file overriding TARGETS list")
    args = parser.parse_args()

    targets_list = TARGETS
    if args.targets_json:
        raw = json.loads(args.targets_json.read_text(encoding="utf-8"))
        targets_list = [LabTarget(**item) for item in raw]

    base_url = args.url.rstrip("/")
    st, health = http_json("GET", f"{base_url}/health")
    if st != 200 or not health.get("model_ready"):
        raise SystemExit(f"DecisionEngine not ready at {base_url}: {health}")

    versions = register_all_arena_pipelines(base_url)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as fp:
        for ep in range(1, args.episodes + 1):
            summary = asyncio.run(run_episode(ep, base_url, versions, args.bulk, fp, targets=targets_list))
            print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
