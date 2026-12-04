"""DecisionEngine CLI (`de`) built on top of the DecisionEngine REST API."""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx


def _client(base_url: str, api_key: str | None) -> httpx.Client:
    headers: dict[str, str] = {}
    if api_key:
        headers["X-API-Key"] = api_key
    return httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=120.0)


def _parse_state(raw: str) -> str | dict[str, Any]:
    s = raw.strip()
    if s.startswith("{") and s.endswith("}"):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return raw


def _encode_image(path_or_uri: str) -> str:
    if path_or_uri.startswith(("http://", "https://", "data:image/")):
        return path_or_uri
    p = Path(path_or_uri)
    if not p.is_file():
        raise FileNotFoundError(f"Image file not found: {path_or_uri}")
    mime, _ = mimetypes.guess_type(str(p))
    mime = mime or "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _print_answers(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, indent=2))
        return
    model = result.get("model", "unknown")
    ms = (result.get("timing") or {}).get("inference_ms")
    header = f"Model: {model}" + (f"  ({ms:.1f} ms)" if isinstance(ms, (int, float)) else "")
    print(header)
    print("-" * len(header))
    for field, ans in (result.get("answers") or {}).items():
        decision = ans.get("decision")
        conf = ans.get("confidence", 0.0)
        print(f"  {field}: {decision} (confidence={conf:.3f})")
        for opt, prob in (ans.get("probabilities") or {}).items():
            bar = "#" * int(round(prob * 20))
            print(f"    {opt:<16} {prob:6.3f}  |{bar:<20}|")


def _print_cascade_trace(trace: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(trace, indent=2))
        return
    name = trace.get("graph_name", "graph")
    ver = trace.get("graph_version", 1)
    total_ms = trace.get("total_ms", 0.0)
    steps = trace.get("steps") or []
    hdr = f"Cascade: {name} v{ver}  ({len(steps)} steps · {total_ms:.1f} ms)"
    print(hdr)
    print("=" * len(hdr))
    for idx, step in enumerate(steps, start=1):
        nid = step["node_id"]
        ntype = step["node_type"]
        ms = step["elapsed_ms"]
        print(f"\n[{idx}] {nid} ({ntype})  {ms:.1f} ms")
        out = step.get("output") or {}
        if ntype == "decision":
            for field, ans in out.items():
                dec = ans.get("decision")
                conf = ans.get("confidence", 0.0)
                print(f"    {field}: {dec} (confidence={conf:.3f})")
                probs = list((ans.get("probabilities") or {}).items())
                if ans.get("type") == "noul" and len(probs) == 2 and probs[0][0] == "no":
                    probs = [probs[1], probs[0]]
                for opt, prob in probs:
                    bar = "#" * int(round(prob * 20))
                    print(f"      {opt:<16} {prob:6.3f}  |{bar:<20}|")
        else:
            for k, v in out.items():
                print(f"    {k} = {json.dumps(v, ensure_ascii=False)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="de", description="DecisionEngine REST CLI")
    parser.add_argument(
        "--url",
        default=os.environ.get("DECISION_API_URL", "http://127.0.0.1:8000"),
        help="DecisionEngine API base URL (env: DECISION_API_URL).",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("DECISION_API_KEY") or None,
        help="Optional API key (env: DECISION_API_KEY).",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output raw JSON.")
    sub = parser.add_subparsers(dest="command", required=True)

    # health
    sub.add_parser("health", help="Check API health.")

    # predict
    p_pred = sub.add_parser("predict", help="Run synchronous /predict.")
    p_pred.add_argument("--state", required=True, help="State string or JSON object.")
    p_pred.add_argument("--questions", help="Questions JSON string or @file.json.")
    p_pred.add_argument("--schema", help="Registered schema name (alternative to --questions).")
    p_pred.add_argument("--schema-version", type=int, default=1, help="Registered schema version.")
    p_pred.add_argument("--image", action="append", default=[], help="Image URL, data URI, or local file.")

    # jobs
    p_jobs = sub.add_parser("jobs", help="Manage async GPU jobs.")
    jobs_sub = p_jobs.add_subparsers(dest="jobs_cmd", required=True)

    p_js = jobs_sub.add_parser("submit", help="Submit an async job.")
    p_js.add_argument("--state", required=True, help="State string or JSON object.")
    p_js.add_argument("--questions", help="Questions JSON string or @file.json.")
    p_js.add_argument("--schema", help="Registered schema name.")
    p_js.add_argument("--schema-version", type=int, default=1)
    p_js.add_argument("--priority", type=int, default=0)
    p_js.add_argument("--image", action="append", default=[])
    p_js.add_argument("--watch", action="store_true", help="Poll until the job finishes.")

    p_jl = jobs_sub.add_parser("ls", help="List recent jobs.")
    p_jl.add_argument("--status", default=None)
    p_jl.add_argument("--limit", type=int, default=20)

    p_jg = jobs_sub.add_parser("status", help="Get job status by ID.")
    p_jg.add_argument("job_id")
    p_jg.add_argument("--watch", action="store_true")

    # audit
    p_aud = sub.add_parser("audit", help="List recent decision audit logs.")
    p_aud.add_argument("--limit", type=int, default=20)

    # schemas
    p_sch = sub.add_parser("schemas", help="Manage SchemaRegistry.")
    sch_sub = p_sch.add_subparsers(dest="schemas_cmd", required=True)
    p_sl = sch_sub.add_parser("ls", help="List registered schemas.")
    p_sl.add_argument("--name", default=None)
    p_sp = sch_sub.add_parser("push", help="Register a new schema version.")
    p_sp.add_argument("--name", required=True)
    p_sp.add_argument("--version", type=int, default=1)
    p_sp.add_argument("--description", default=None)
    p_sp.add_argument("--questions", required=True, help="Questions JSON string or @file.json.")

    # models
    p_mod = sub.add_parser("models", help="Manage ModelConfigRegistry.")
    mod_sub = p_mod.add_subparsers(dest="models_cmd", required=True)
    mod_sub.add_parser("ls", help="List registered model configs.")
    p_ma = mod_sub.add_parser("activate", help="Activate a registered model config.")
    p_ma.add_argument("name")

    # run (.de DSL file)
    p_run = sub.add_parser("run", help="Compile and execute a .de cascade file against the API.")
    p_run.add_argument("dsl_file", type=Path, help="Path to a .de cascade file.")
    p_run.add_argument("--input", dest="input_file", type=Path, default=None, help="JSON file with {state, images?}.")
    p_run.add_argument("--state", default=None, help="Inline state string or JSON object.")
    p_run.add_argument("--image", action="append", default=[], help="Optional image URL, data URI, or local file.")

    # diagram (.de -> Mermaid)
    p_diag = sub.add_parser("diagram", help="Render a .de cascade file as a Mermaid flowchart.")
    p_diag.add_argument("dsl_file", type=Path, help="Path to a .de cascade file.")

    # validate (.de static + semantic linter)
    p_val = sub.add_parser(
        "validate",
        help="Statically & semantically lint .de pipeline files, directories, and Markdown snippets.",
    )
    p_val.add_argument(
        "dsl_paths",
        nargs="+",
        type=Path,
        help="One or more .de/.md files or directories to validate.",
    )
    p_val.add_argument(
        "--check-tools",
        action="store_true",
        help="Verify static/dynamic tool names and parameter signatures against @tool registry.",
    )
    p_val.add_argument(
        "--strict",
        action="store_true",
        help="Treat lint warnings (e.g. DE007..DE009) as non-zero exit errors.",
    )
    p_val.add_argument(
        "--markdown",
        action="store_true",
        help="Also lint complete fenced ```de / ```yaml pipeline blocks inside .md files.",
    )
    p_val.add_argument(
        "--json",
        dest="val_json",
        action="store_true",
        help="Output structured JSON diagnostics.",
    )

    # speedcheck
    p_spd = sub.add_parser("speedcheck", help="Benchmark live API latency and throughput.")
    p_spd.add_argument("-n", "--requests", type=int, default=20, help="Measured requests (default: 20).")
    p_spd.add_argument("-c", "--concurrency", type=int, default=4, help="Concurrent workers (default: 4).")
    p_spd.add_argument("--warmup", type=int, default=2, help="Warmup requests before timing (default: 2).")
    p_spd.add_argument("--schema", default=None, help="Optional registered schema name.")
    p_spd.add_argument("--schema-version", type=int, default=1)

    return parser


def _load_json_arg(val: str) -> dict[str, Any]:
    if val.startswith("@"):
        return json.loads(Path(val[1:]).read_text(encoding="utf-8"))
    return json.loads(val)


def main(argv: list[str] | None = None, *, client: httpx.Client | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    owned = client is None
    http = client or _client(args.url, args.api_key)
    try:
        if args.command == "health":
            r = http.get("/health")
            r.raise_for_status()
            print(json.dumps(r.json(), indent=2) if args.as_json else f"OK: {r.json()}")
            return 0

        if args.command == "predict":
            images = [_encode_image(i) for i in args.image] or None
            state = _parse_state(args.state)
            if args.schema:
                r = http.post(
                    f"/schemas/{args.schema}/{args.schema_version}/predict",
                    json={"state": state, "images": images},
                )
            else:
                if not args.questions:
                    parser.error("Provide either --questions or --schema.")
                r = http.post(
                    "/predict",
                    json={
                        "state": state,
                        "questions": _load_json_arg(args.questions),
                        "images": images,
                    },
                )
            r.raise_for_status()
            _print_answers(r.json(), args.as_json)
            return 0

        if args.command == "jobs":
            if args.jobs_cmd == "ls":
                params: dict[str, Any] = {"limit": args.limit}
                if args.status:
                    params["status"] = args.status
                r = http.get("/jobs", params=params)
                r.raise_for_status()
                jobs = r.json()
                if args.as_json:
                    print(json.dumps(jobs, indent=2))
                else:
                    for j in jobs:
                        print(f"{j['job_id']}  {j['status']:<10}  prio={j['priority']}  attempts={j['attempts']}")
                return 0

            if args.jobs_cmd == "submit":
                images = [_encode_image(i) for i in args.image] or None
                state = _parse_state(args.state)
                if args.schema:
                    r = http.post(
                        f"/schemas/{args.schema}/{args.schema_version}/jobs",
                        json={"state": state, "images": images, "priority": args.priority},
                    )
                else:
                    if not args.questions:
                        parser.error("Provide either --questions or --schema.")
                    r = http.post(
                        "/jobs",
                        params={"priority": args.priority},
                        json={
                            "state": state,
                            "questions": _load_json_arg(args.questions),
                            "images": images,
                        },
                    )
                r.raise_for_status()
                data = r.json()
                if not args.watch:
                    print(json.dumps(data, indent=2) if args.as_json else f"Submitted job {data['job_id']} ({data['status']})")
                    return 0
                job_id = data["job_id"]
                while True:
                    sr = http.get(f"/jobs/{job_id}")
                    sr.raise_for_status()
                    sdata = sr.json()
                    if sdata["status"] in ("succeeded", "failed"):
                        if sdata["status"] == "succeeded" and sdata.get("response"):
                            _print_answers(sdata["response"], args.as_json)
                        else:
                            print(json.dumps(sdata, indent=2))
                        return 0 if sdata["status"] == "succeeded" else 1
                    time.sleep(0.5)

            if args.jobs_cmd == "status":
                while True:
                    r = http.get(f"/jobs/{args.job_id}")
                    r.raise_for_status()
                    sdata = r.json()
                    if not args.watch or sdata["status"] in ("succeeded", "failed"):
                        if sdata["status"] == "succeeded" and sdata.get("response") and not args.as_json:
                            _print_answers(sdata["response"], False)
                        else:
                            print(json.dumps(sdata, indent=2))
                        return 0
                    time.sleep(0.5)

        if args.command == "audit":
            r = http.get("/audit", params={"limit": args.limit})
            r.raise_for_status()
            rows = r.json()
            if args.as_json:
                print(json.dumps(rows, indent=2))
            else:
                for row in rows:
                    print(f"{row['created_at']}  {row['model']:<28}  id={row['id']}")
            return 0

        if args.command == "schemas":
            if args.schemas_cmd == "ls":
                params = {"name": args.name} if args.name else {}
                r = http.get("/schemas", params=params)
                r.raise_for_status()
                rows = r.json()
                if args.as_json:
                    print(json.dumps(rows, indent=2))
                else:
                    for s in rows:
                        print(f"{s['name']} v{s['version']}  ({len(s['questions_schema'])} questions)")
                return 0
            if args.schemas_cmd == "push":
                r = http.post(
                    "/schemas",
                    json={
                        "name": args.name,
                        "version": args.version,
                        "description": args.description,
                        "questions_schema": _load_json_arg(args.questions),
                    },
                )
                r.raise_for_status()
                print(json.dumps(r.json(), indent=2))
                return 0

        if args.command == "models":
            if args.models_cmd == "ls":
                r = http.get("/models")
                r.raise_for_status()
                rows = r.json()
                if args.as_json:
                    print(json.dumps(rows, indent=2))
                else:
                    for m in rows:
                        flag = "* " if m["is_active"] else "  "
                        print(f"{flag}{m['name']:<24} T={m['temperature']:.4f}  {m['checkpoint_path']}")
                return 0
            if args.models_cmd == "activate":
                r = http.patch(f"/models/{args.name}/activate")
                r.raise_for_status()
                print(json.dumps(r.json(), indent=2))
                return 0

        if args.command == "run":
            from decision_engine.dsl import compile_dsl_file

            graph = compile_dsl_file(args.dsl_file)
            images: list[str] | None = [_encode_image(i) for i in args.image] or None
            if args.input_file is not None:
                inp = json.loads(args.input_file.read_text(encoding="utf-8"))
                state = inp["state"]
                if inp.get("images") and not images:
                    images = [_encode_image(i) for i in inp["images"]]
            elif args.state is not None:
                state = _parse_state(args.state)
            else:
                parser.error("Provide either --input <file.json> or --state <text-or-json>.")
            r = http.post(
                "/pipelines/run",
                json={"graph": graph.model_dump(), "state": state, "images": images},
            )
            r.raise_for_status()
            _print_cascade_trace(r.json(), args.as_json)
            return 0

        if args.command == "diagram":
            from decision_engine.dsl import compile_dsl_file
            from decision_engine.graph import to_mermaid

            print(to_mermaid(compile_dsl_file(args.dsl_file)))
            return 0

        if args.command == "validate":
            from decision_engine.dsl import DslDiagnostic, lint_dsl_file, lint_markdown_dsl_file
            from decision_engine.tools import list_code_tools

            known = {t.name: t for t in list_code_tools()} if args.check_tools else None
            de_targets: list[Path] = []
            md_targets: list[Path] = []
            missing: list[Path] = []
            for raw_p in args.dsl_paths:
                if not raw_p.exists():
                    missing.append(raw_p)
                    continue
                if raw_p.is_dir():
                    de_targets.extend(sorted(raw_p.rglob("*.de")))
                    if args.markdown:
                        md_targets.extend(sorted(raw_p.rglob("*.md")))
                elif raw_p.suffix == ".md":
                    md_targets.append(raw_p)
                else:
                    de_targets.append(raw_p)

            all_diags: list[DslDiagnostic] = [
                DslDiagnostic(code="DE000", severity="error", message="Path does not exist.", location=str(m))
                for m in missing
            ]
            for dp in de_targets:
                all_diags.extend(lint_dsl_file(dp, known_tools=known))
            md_blocks_checked = 0
            for mp in md_targets:
                cnt, m_diags = lint_markdown_dsl_file(mp, known_tools=known)
                md_blocks_checked += cnt
                all_diags.extend(m_diags)

            err_cnt = sum(1 for d in all_diags if d.severity == "error")
            warn_cnt = sum(1 for d in all_diags if d.severity == "warning")
            failed = err_cnt > 0 or (args.strict and warn_cnt > 0)

            if args.as_json or args.val_json:
                print(
                    json.dumps(
                        {
                            "ok": not failed,
                            "de_files_checked": len(de_targets),
                            "md_blocks_checked": md_blocks_checked,
                            "errors": err_cnt,
                            "warnings": warn_cnt,
                            "diagnostics": [d.to_dict() for d in all_diags],
                        },
                        indent=2,
                    )
                )
            else:
                for d in all_diags:
                    print(d.format(), file=sys.stderr)
                if not failed:
                    if len(args.dsl_paths) == 1 and args.dsl_paths[0].is_file() and args.dsl_paths[0].suffix != ".md":
                        print(f"OK: {args.dsl_paths[0]} is valid.")
                    else:
                        md_note = f", {md_blocks_checked} markdown block(s)" if (args.markdown or md_targets) else ""
                        w_note = f" ({warn_cnt} warning(s))" if warn_cnt else ""
                        print(f"OK: {len(de_targets)} .de file(s){md_note} validated{w_note}.")
            return 1 if failed else 0

        if args.command == "speedcheck":
            default_payload: dict[str, Any] = {
                "state": "Customer ordered a laptop with a cracked screen and requested a refund.",
                "questions": {
                    "approve_refund": {
                        "type": "noul",
                        "instructions": "Should we approve the refund?",
                    },
                    "priority": {
                        "type": "choice",
                        "instructions": "What support priority?",
                        "criteria": {
                            "low": "Minor issue.",
                            "medium": "Standard request.",
                            "high": "Urgent high-value issue.",
                        },
                    },
                },
            }

            def _do_one() -> tuple[float, int, str | None]:
                t0 = time.perf_counter()
                try:
                    if args.schema:
                        resp = http.post(
                            f"/schemas/{args.schema}/{args.schema_version}/predict",
                            json={"state": default_payload["state"]},
                        )
                    else:
                        resp = http.post("/predict", json=default_payload)
                    resp.raise_for_status()
                    data = resp.json()
                    q_cnt = len(data.get("answers") or {})
                    return (time.perf_counter() - t0) * 1000.0, q_cnt, None
                except Exception as exc:
                    return (time.perf_counter() - t0) * 1000.0, 0, str(exc)

            for _ in range(max(0, args.warmup)):
                _do_one()

            latencies: list[float] = []
            total_questions = 0
            errors = 0
            wall_t0 = time.perf_counter()
            if args.concurrency <= 1 or not owned:
                for _ in range(args.requests):
                    ms, q_cnt, err = _do_one()
                    if err is None:
                        latencies.append(ms)
                        total_questions += q_cnt
                    else:
                        errors += 1
            else:
                with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
                    futs = [pool.submit(_do_one) for _ in range(args.requests)]
                    for fut in as_completed(futs):
                        ms, q_cnt, err = fut.result()
                        if err is None:
                            latencies.append(ms)
                            total_questions += q_cnt
                        else:
                            errors += 1
            wall_s = max(time.perf_counter() - wall_t0, 1e-6)
            latencies.sort()
            ok_cnt = len(latencies)
            p50 = latencies[int(0.50 * (ok_cnt - 1))] if ok_cnt else 0.0
            p95 = latencies[int(0.95 * (ok_cnt - 1))] if ok_cnt else 0.0
            mean_ms = sum(latencies) / ok_cnt if ok_cnt else 0.0
            rps = ok_cnt / wall_s
            qps = total_questions / wall_s
            summary = {
                "requests": args.requests,
                "succeeded": ok_cnt,
                "errors": errors,
                "questions": total_questions,
                "concurrency": args.concurrency,
                "wall_s": round(wall_s, 3),
                "mean_ms": round(mean_ms, 2),
                "p50_ms": round(p50, 2),
                "p95_ms": round(p95, 2),
                "req_per_sec": round(rps, 2),
                "q_per_sec": round(qps, 2),
                "q_per_min": round(qps * 60.0, 1),
                "q_per_hr": round(qps * 3600.0, 0),
            }
            if args.as_json:
                print(json.dumps(summary, indent=2))
            else:
                print(
                    f"Speedcheck: {ok_cnt}/{args.requests} ok ({errors} err) in {wall_s:.2f}s "
                    f"[concurrency={args.concurrency}]"
                )
                print(f"  Latency:    mean={mean_ms:.1f}ms  p50={p50:.1f}ms  p95={p95:.1f}ms")
                print(
                    f"  Throughput: {rps:.1f} req/s  |  "
                    f"{qps:.1f} q/s  ·  {qps * 60:.0f} q/min  ·  {qps * 3600:,.0f} q/hr"
                )
            return 0 if errors == 0 else 1

        return 0
    except httpx.HTTPStatusError as exc:
        print(f"HTTP {exc.response.status_code}: {exc.response.text}", file=sys.stderr)
        return 1
    finally:
        if owned:
            http.close()


if __name__ == "__main__":
    raise SystemExit(main())
