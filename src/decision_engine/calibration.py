"""Post-hoc temperature scaling and checkpoint calibration artifact verification."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from decision_engine.errors import ModelArtifactError
from decision_engine.models import argmax_lexical

DEFAULT_TEMPERATURE = 1.99241824


def validate_temperature(temperature: float) -> float:
    temp = float(temperature)
    if not math.isfinite(temp) or temp <= 0.0:
        raise ValueError("Temperature must be finite and positive")
    return temp


def calibrate_logits(logits: list[float], values: list[str], temperature: float = 1.0) -> dict[str, float]:
    """Compute temperature-scaled softmax directly in logit space to avoid log(0) underflow."""
    temp = validate_temperature(temperature)
    if len(logits) != len(values) or not values:
        raise ValueError("logits and values must be non-empty and have the same length")
    scaled = [float(z) / temp for z in logits]
    max_z = max(scaled)
    weights = [math.exp(z - max_z) for z in scaled]
    total = sum(weights)
    probs = {val: w / total for val, w in zip(values, weights, strict=True)}
    # Verify argmax preservation against unscaled logits
    raw_max = max(logits)
    raw_weights = [math.exp(float(z) - raw_max) for z in logits]
    raw_total = sum(raw_weights)
    raw_probs = {val: w / raw_total for val, w in zip(values, raw_weights, strict=True)}
    if argmax_lexical(probs) != argmax_lexical(raw_probs):
        raise ArithmeticError("Floating-point temperature scaling changed argmax")
    return probs


def _resolve_checkpoint_dir(checkpoint: str | Path) -> Path:
    ckpt_dir = Path(checkpoint)
    if ckpt_dir.is_dir():
        return ckpt_dir
    try:
        from huggingface_hub import snapshot_download

        resolved = snapshot_download(repo_id=str(checkpoint), local_files_only=True)
        return Path(resolved)
    except Exception as exc:
        raise ModelArtifactError(
            f"Checkpoint directory not found locally or in HF cache: {checkpoint}"
        ) from exc


def load_calibration(calibration_path: str | Path, checkpoint: str | Path) -> float:
    """Load and fail-closed verify a temperature calibration artifact against checkpoint hashes."""
    cal_file = Path(calibration_path)
    ckpt_dir = _resolve_checkpoint_dir(checkpoint)
    try:
        config = json.loads(cal_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ModelArtifactError(f"Failed to read calibration file {cal_file}: {exc}") from exc

    if config.get("method") != "temperature-scaling" or config.get("fit_split") != "calibration":
        raise ModelArtifactError("Unsupported calibration artifact")

    hashes = config.get("checkpoint_hashes")
    if not isinstance(hashes, dict):
        raise ModelArtifactError("Calibration artifact is missing checkpoint_hashes")
    has_weights = (
        "model.safetensors.index.json" in hashes or "model.safetensors" in hashes
    )
    if not ({"config.json", "tokenizer.json"} <= set(hashes) and has_weights):
        raise ModelArtifactError("Calibration artifact is missing required checkpoint hashes")

    for name, expected in hashes.items():
        if Path(name).name != name or name in {".", ".."}:
            raise ModelArtifactError(f"Invalid checkpoint hash filename: {name!r}")
        target = ckpt_dir / name
        if not target.is_file():
            raise ModelArtifactError(f"Missing checkpoint file referenced by calibration: {name}")
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(8 << 20), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ModelArtifactError(f"Checkpoint file hash mismatch: {name}")

    return validate_temperature(config["temperature"])
