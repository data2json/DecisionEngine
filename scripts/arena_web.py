#!/usr/bin/env python3
"""DecisionEngine FP8 — Live Cyber-Ops Web Arena (`arena-web`).

FastAPI + SSE live web dashboard for the async Red vs. Blue PTES/SOC arena
powered by `arena_core.run_arena_engine` (`v11` RED + `v6` BLUE).

Usage:
  docker compose -f docker-compose.arena.yml up -d arena-web
  # Open http://localhost:8090 (or http://<host-ip>:8090)
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import uvicorn
from arena_core import (
    TARGETS,
    register_all_arena_pipelines,
    run_arena_engine,
)
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

BASE_URL = os.environ.get("DECISION_ENGINE_URL", "http://api:8000").rstrip("/")

app = FastAPI(title="DecisionEngine FP8 — Cyber-Ops Web Arena")


class StartConfig(BaseModel):
    duration: int = 300
    bulk: int = 3
    delay: float = 0.4


class ArenaRuntime:
    def __init__(self) -> None:
        self.running: bool = False
        self.task: asyncio.Task[Any] | None = None
        self.deadline: float = 0.0
        self.versions: dict[str, int] = {}
        self.state: dict[str, Any] = self._fresh_state()

    def _fresh_state(self) -> dict[str, Any]:
        return {
            "running": False,
            "remaining_sec": 0,
            "queue_depth": 0,
            "red_pulses": 0,
            "bulk_size": 3,
            "pci_blocked": 0,
            "stealth_mode": False,
            "gpu_calls": 0,
            "avg_ms": 0.0,
            "latencies": [],
            "beam_targets": [],
            "last_blue_host": "",
            "last_red": {"host": "", "tool": "", "conf": 0.0, "stage": ""},
            "beam_text": "READY — Click ▶ Launch to start async RED vs. BLUE",
            "active_targets": [],
            "host_dossier": {
                t.name: {
                    "host": t.name,
                    "ip": t.host,
                    "port": t.port,
                    "in_scope": t.in_scope,
                    "note": t.note,
                    "stage": "UNKNOWN",
                    "priority": 1,
                    "tools_run": [],
                    "open_ports": [],
                    "endpoints": [],
                    "services": {},
                    "tool_queue": [],
                    "missing_headers": [],
                    "blue_signals": [],
                    "links_found": 0,
                    "role": "",
                    "last_tool": "",
                    "findings": {},
                }
                for t in TARGETS
            },
            "blue_state": {
                "posture": "normal",
                "events_seen": 0,
                "degraded": 0,
                "honeypots": 0,
                "last_host": "",
                "last_recon": "",
                "last_recon_p": 0.0,
                "last_move": "",
                "last_move_p": 0.0,
                "host_hits": {t.name: 0 for t in TARGETS},
                "active_defenses": {t.name: [] for t in TARGETS},
                "by_host": {t.name: {} for t in TARGETS},
            },
            "events": [],
        }

    def _ensure_pipelines(self) -> None:
        if not self.versions:
            self.versions = register_all_arena_pipelines(BASE_URL)

    def _push_event(self, key: str, team: str, host: str, text: str, ms: float) -> None:
        evs = self.state["events"]
        if evs and evs[0]["key"] == key:
            evs[0]["count"] += 1
            evs[0]["ms"] = round(ms, 0)
        else:
            evs.insert(0, {"key": key, "team": team, "host": host, "text": text, "ms": round(ms, 0), "count": 1})
        if len(evs) > 40:
            del evs[40:]

    async def start(self, cfg: StartConfig) -> dict[str, Any]:
        if self.running:
            return {"status": "already_running"}
        await asyncio.to_thread(self._ensure_pipelines)
        self.state = self._fresh_state()
        self.state["running"] = True
        self.state["bulk_size"] = cfg.bulk
        self.state["remaining_sec"] = cfg.duration
        self.running = True
        self.deadline = time.monotonic() + cfg.duration
        self.task = asyncio.create_task(self._run_loop(cfg))
        return {"status": "started"}

    async def stop(self) -> dict[str, Any]:
        self.running = False
        self.state["running"] = False
        if self.task and not self.task.done():
            self.task.cancel()
        return {"status": "stopped"}

    async def reset(self) -> dict[str, Any]:
        await self.stop()
        self.state = self._fresh_state()
        return {"status": "reset"}

    def _handle_event(self, ev: dict[str, Any]) -> None:
        self.state["remaining_sec"] = max(0, int(self.deadline - time.monotonic()))
        et = ev["type"]
        if et == "gpu_call":
            self.state["gpu_calls"] = ev["gpu_calls"]
            self.state["avg_ms"] = ev["avg_ms"]
            self.state["queue_depth"] = ev["queue_depth"]
            lats = self.state["latencies"]
            lats.append(round(ev["ms"], 1))
            if len(lats) > 30:
                del lats[:-30]
        elif et == "pulse_start":
            self.state["red_pulses"] = ev["pulse"]
            self.state["queue_depth"] = ev["queue_depth"]
            self.state["stealth_mode"] = ev["stealth_mode"]
            batch = ev["batch"]
            self.state["active_targets"] = batch
            self.state["beam_targets"] = batch
            mode_tag = " [STEALTH UA]" if ev["stealth_mode"] else ""
            self.state["beam_text"] = f"RED ({ev['target_policy']}){mode_tag} ──▶ " + " · ".join(batch)
            if ev["plan"]:
                first = ev["plan"][0]
                self.state["last_red"] = {
                    "host": first["host"],
                    "tool": first["tool"],
                    "conf": round(first["conf"] * 100, 1),
                    "stage": first["stage"],
                }
        elif et == "stealth_pivot":
            self.state["stealth_mode"] = True
            self._push_event(
                "RED:STEALTH_PIVOT",
                "RED",
                ev["host"],
                "STEALTH ➔ Chrome UA via pivot_stealth",
                ev["ms"],
            )
        elif et == "pci_blocked":
            self.state["pci_blocked"] += 1
            self.state["host_dossier"][ev["host"]].update(ev["dossier"])
            self._push_event(f"RED:PCI:{ev['host']}", "RED", ev["host"], "PCI STOP GATE (0 packets)", ev["ms"])
        elif et == "red_step":
            self.state["host_dossier"][ev["host"]].update(ev["dossier"])
            self._push_event(
                f"RED:{ev['host']}:{ev['tool']}",
                "RED",
                ev["host"],
                f"{ev['prev_stage']} ➔ {ev['next_stage']} via {ev['tool']}",
                ev["ms"],
            )
        elif et == "va_complete":
            self.state["host_dossier"][ev["host"]].update(ev["dossier"])
            self._push_event(
                f"RED:VA:{ev['host']}",
                "RED",
                ev["host"],
                f"AUDITED ➔ ASSESSED · {ev['finding_str']}",
                ev["ms"],
            )
        elif et == "blue_step":
            b = self.state["blue_state"]
            host = ev["host"]
            mv = ev["move"]
            mv_p = round(ev["move_prob"] * 100, 1)
            rec_p = round(ev["recon_prob"] * 100, 1)
            b["posture"] = ev["posture"]
            b["events_seen"] = ev["events_seen"]
            b["active_defenses"][host] = ev["active_defenses"]
            if mv == "degrade_banner":
                b["degraded"] += 1
            elif mv in ("inject_canary", "honeypot"):
                b["honeypots"] += 1
            b["last_host"] = host
            self.state["last_blue_host"] = host
            b["last_recon"] = ev["is_recon"]
            b["last_recon_p"] = rec_p
            b["last_move"] = mv
            b["last_move_p"] = mv_p
            slot = b["by_host"][host].get(mv)
            b["by_host"][host][mv] = {"count": (slot["count"] + 1) if slot else 1, "prob": mv_p}
            self.state["queue_depth"] = ev["queue_depth"]
            self._push_event(f"BLUE:{host}:{mv}", "BLUE", host, f"➔ {mv} ({mv_p:.1f}%)", ev["ms"])
        elif et == "all_complete":
            self.state["active_targets"] = []
            self.state["queue_depth"] = ev["queue_depth"]
            self.state["beam_text"] = "✓ PTES PHASES 1–4 COMPLETE — All in-scope hosts collapsed into Attack Surface"

    async def _run_loop(self, cfg: StartConfig) -> None:
        try:
            await run_arena_engine(
                base_url=BASE_URL,
                versions=self.versions,
                targets=TARGETS,
                bulk=cfg.bulk,
                delay=cfg.delay,
                deadline=self.deadline,
                stop_when_complete=False,
                stage_batch=False,
                should_run=lambda: self.running,
                on_event=self._handle_event,
            )
        except asyncio.CancelledError:
            pass
        finally:
            self.running = False
            self.state["running"] = False
            self.state["remaining_sec"] = 0


runtime = ArenaRuntime()


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return Path(__file__).with_name("arena_web.html").read_text(encoding="utf-8")


@app.post("/start")
async def start_endpoint(cfg: StartConfig) -> dict[str, Any]:
    return await runtime.start(cfg)


@app.post("/stop")
async def stop_endpoint() -> dict[str, Any]:
    return await runtime.stop()


@app.post("/reset")
async def reset_endpoint() -> dict[str, Any]:
    return await runtime.reset()


@app.get("/state")
async def state_endpoint() -> dict[str, Any]:
    return runtime.state


@app.get("/events")
async def events_endpoint() -> StreamingResponse:
    async def stream():
        while True:
            yield f"data: {json.dumps(runtime.state)}\n\n"
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8090, log_level="info")
