"""Fit post-hoc temperature scaling for an Intern-Decision checkpoint and write a verified artifact."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from decision_engine.calibration import DEFAULT_TEMPERATURE, _resolve_checkpoint_dir
from decision_engine.continuous import ContinuousBatchEngine
from decision_engine.engine import HFDecisionEngine


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _metrics_at_temperature(
    samples: list[tuple[list[float], int]],
    temperature: float,
    *,
    num_bins: int = 15,
) -> tuple[float, float, float]:
    """Return (NLL, Brier, ECE) for (log_probs_at_T1, target_idx) samples at temperature T."""
    n = len(samples)
    if n == 0:
        return 0.0, 0.0, 0.0
    nll_sum = 0.0
    brier_sum = 0.0
    bin_conf = [0.0] * num_bins
    bin_acc = [0.0] * num_bins
    bin_cnt = [0] * num_bins

    for log_p, target_idx in samples:
        scaled = [z / temperature for z in log_p]
        m = max(scaled)
        exps = [math.exp(z - m) for z in scaled]
        total = sum(exps)
        probs = [e / total for e in exps]

        p_true = max(probs[target_idx], 1e-12)
        nll_sum += -math.log(p_true)
        brier_sum += sum((p - (1.0 if i == target_idx else 0.0)) ** 2 for i, p in enumerate(probs))

        pred_idx = max(range(len(probs)), key=lambda i: probs[i])
        conf = probs[pred_idx]
        acc = 1.0 if pred_idx == target_idx else 0.0
        b = min(int(conf * num_bins), num_bins - 1)
        bin_conf[b] += conf
        bin_acc[b] += acc
        bin_cnt[b] += 1

    ece = sum(
        (bin_cnt[b] / n) * abs((bin_acc[b] / bin_cnt[b]) - (bin_conf[b] / bin_cnt[b]))
        for b in range(num_bins)
        if bin_cnt[b] > 0
    )
    return nll_sum / n, brier_sum / n, ece


def _fit_temperature_golden(
    samples: list[tuple[list[float], int]],
    lo: float = 0.25,
    hi: float = 5.0,
    iters: int = 60,
) -> float:
    """Golden-section search for T minimizing NLL."""
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = lo, hi
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc = _metrics_at_temperature(samples, c)[0]
    fd = _metrics_at_temperature(samples, d)[0]
    for _ in range(iters):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = _metrics_at_temperature(samples, c)[0]
        else:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = _metrics_at_temperature(samples, d)[0]
    return (a + b) / 2.0


def _load_benchmark_rows(bench_dir: Path, max_per_split: int) -> list[tuple[dict[str, Any], dict[str, str]]]:
    splits = [
        bench_dir / "jevbench/easy.jsonl",
        bench_dir / "jevbench/original.jsonl",
        bench_dir / "jevbench/hard.jsonl",
        bench_dir / "typed_decisions/test.jsonl",
        bench_dir / "toolace/test.jsonl",
    ]
    items: list[tuple[dict[str, Any], dict[str, str]]] = []
    for path in splits:
        if not path.is_file():
            continue
        count = 0
        with path.open(encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                if "question" in row and "expected" in row:
                    req = {"state": row["state"], "questions": {"decision": row["question"]}}
                    targets = {"decision": str(row["expected"])}
                else:
                    req = {"state": row["state"], "questions": row["questions"]}
                    targets = {k: str(v["label"]) for k, v in row["targets"].items()}
                items.append((req, targets))
                count += 1
                if count >= max_per_split:
                    break
    return items


async def _collect_samples(
    checkpoint: str,
    items: list[tuple[dict[str, Any], dict[str, str]]],
    max_batch_size: int,
) -> list[tuple[list[float], int]]:
    engine = HFDecisionEngine(checkpoint, temperature=1.0, local_files_only=True)
    cb = ContinuousBatchEngine(engine, max_batch_size=max_batch_size)
    samples: list[tuple[list[float], int]] = []
    sem = asyncio.Semaphore(max_batch_size)

    async def run_one(req: dict[str, Any], targets: dict[str, str]) -> None:
        async with sem:
            res = await cb.predict(req)
        for field_name, expected in targets.items():
            probs_map = res["answers"][field_name]["probabilities"]
            keys = list(probs_map.keys())
            if expected not in probs_map:
                continue
            target_idx = keys.index(expected)
            log_p = [math.log(max(float(probs_map[k]), 1e-12)) for k in keys]
            samples.append((log_p, target_idx))

    await asyncio.gather(*(run_one(req, tgt) for req, tgt in items))
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=str)
    parser.add_argument("--benchmarks-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-per-split", type=int, default=100)
    parser.add_argument("--max-batch-size", type=int, default=16)
    args = parser.parse_args()

    items = _load_benchmark_rows(args.benchmarks_dir, args.max_per_split)
    print(f"Loaded {len(items)} calibration requests from {args.benchmarks_dir}")
    samples = asyncio.run(_collect_samples(args.checkpoint, items, args.max_batch_size))
    print(f"Collected {len(samples)} decision field samples at T=1.0")

    t_opt = _fit_temperature_golden(samples)
    for label, temp in [
        ("Uncalibrated (T=1.0)", 1.0),
        (f"Default BF16 (T={DEFAULT_TEMPERATURE:.4f})", DEFAULT_TEMPERATURE),
        (f"Fitted FP8   (T={t_opt:.6f})", t_opt),
    ]:
        nll, brier, ece = _metrics_at_temperature(samples, temp)
        print(f"  {label:<32} NLL={nll:.4f}  Brier={brier:.4f}  ECE={ece:.4f}")

    ckpt_dir = _resolve_checkpoint_dir(args.checkpoint)
    weight_file = (
        "model.safetensors.index.json"
        if (ckpt_dir / "model.safetensors.index.json").is_file()
        else "model.safetensors"
    )
    hashes = {
        name: _sha256_file(ckpt_dir / name)
        for name in ("config.json", "tokenizer.json", weight_file)
    }
    nll_opt, brier_opt, ece_opt = _metrics_at_temperature(samples, t_opt)
    artifact = {
        "method": "temperature-scaling",
        "fit_split": "calibration",
        "checkpoint": args.checkpoint,
        "temperature": round(t_opt, 8),
        "num_fields": len(samples),
        "metrics": {
            "nll": round(nll_opt, 6),
            "brier": round(brier_opt, 6),
            "ece": round(ece_opt, 6),
        },
        "checkpoint_hashes": hashes,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote calibration artifact to {args.output}")


if __name__ == "__main__":
    main()
