"""Native Hugging Face single-pass DecisionEngine using Intern-Decision checkpoints."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from decision_engine.alignment import validate_response_against_request
from decision_engine.calibration import DEFAULT_TEMPERATURE, calibrate_logits, load_calibration
from decision_engine.compiler import compile_request
from decision_engine.errors import ContextLengthError, ModelArtifactError
from decision_engine.media import ContentAddressedMediaStore
from decision_engine.models import (
    DECISION_TOKEN,
    DecisionRequest,
    DecisionResponse,
    argmax_lexical,
)


class HFDecisionEngine:
    """Single-pass masked-next-token decision engine backed by Qwen3_5ForConditionalGeneration."""

    def __init__(
        self,
        checkpoint: str | Path,
        *,
        processor_path: str | Path | None = None,
        max_length: int = 8192,
        temperature: float | None = None,
        calibration_path: str | Path | None = None,
        device: str = "cuda",
        dtype: str = "bfloat16",
        attn_implementation: str = "sdpa",
        media_store: ContentAddressedMediaStore | None = None,
        local_files_only: bool = True,
    ) -> None:
        import torch
        from transformers import AutoProcessor, AutoTokenizer, Qwen3_5ForConditionalGeneration

        checkpoint_str = str(checkpoint)
        checkpoint_path = Path(checkpoint_str)
        if checkpoint_path.exists():
            self.checkpoint = str(checkpoint_path.resolve())
            self.model_name = checkpoint_path.resolve().name
        else:
            # Hugging Face Hub repo ID resolved from local HF cache (HF_HOME).
            self.checkpoint = checkpoint_str
            self.model_name = checkpoint_str.rsplit("/", 1)[-1]
        self.max_length = max_length
        self.device = torch.device(device)
        self.media_store = media_store or ContentAddressedMediaStore()

        if calibration_path is not None:
            self.temperature = load_calibration(calibration_path, self.checkpoint)
            self.calibration_source = str(Path(calibration_path).resolve())
        else:
            self.temperature = DEFAULT_TEMPERATURE if temperature is None else float(temperature)
            self.calibration_source = None

        self.tokenizer = AutoTokenizer.from_pretrained(
            self.checkpoint, local_files_only=local_files_only
        )
        if DECISION_TOKEN not in self.tokenizer.get_added_vocab():
            raise ModelArtifactError("Checkpoint must include its trained <decision> token")
        self.marker_id = self.tokenizer.convert_tokens_to_ids(DECISION_TOKEN)

        self.processor = AutoProcessor.from_pretrained(
            str(processor_path) if processor_path else self.checkpoint,
            local_files_only=local_files_only,
        )
        self.processor.tokenizer = self.tokenizer

        self.model = (
            Qwen3_5ForConditionalGeneration.from_pretrained(
                self.checkpoint,
                dtype=getattr(torch, dtype),
                local_files_only=local_files_only,
                attn_implementation=attn_implementation,
            )
            .to(self.device)
            .eval()
        )
        if self.marker_id >= self.model.get_input_embeddings().weight.shape[0]:
            raise ModelArtifactError("Decision marker exceeds checkpoint vocabulary")

    def encode_text(self, request: DecisionRequest | dict[str, Any]) -> tuple[Any, Any, Any]:
        """Compile and tokenize a text-only request for continuous batching."""
        parsed_req = (
            request
            if isinstance(request, DecisionRequest)
            else DecisionRequest.model_validate(request)
        )
        compiled = compile_request(parsed_req, num_images=0)
        text = self.tokenizer.apply_chat_template(
            compiled.messages,
            tokenize=False,
            add_generation_prompt=False,
            enable_thinking=False,
            add_vision_id=True,
        )
        batch = self.tokenizer(text, add_special_tokens=False, return_tensors="pt")
        input_tokens = int(batch["input_ids"].shape[-1])
        if input_tokens > self.max_length:
            raise ContextLengthError(
                f"Request has {input_tokens} tokens, exceeding max_length={self.max_length}; "
                "truncation is forbidden"
            )
        positions = (batch["input_ids"][0] == self.marker_id).nonzero().flatten() - 1
        if len(positions) != len(compiled.fields) or bool((positions < 0).any()):
            raise ModelArtifactError("Decision marker count or position mismatch")
        return compiled, batch, positions

    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        """Validate, score in a single forward pass, calibrate, and verify alignment."""
        import torch

        parsed_req = (
            request
            if isinstance(request, DecisionRequest)
            else DecisionRequest.model_validate(request)
        )

        pil_images = []
        if parsed_req.images:
            for uri in parsed_req.images:
                stored = self.media_store.ingest_uri(uri)
                pil_images.append(stored.open_rgb())

        compiled = compile_request(parsed_req, num_images=len(pil_images))
        template = self.processor if pil_images else self.tokenizer
        text = template.apply_chat_template(
            compiled.messages,
            tokenize=False,
            add_generation_prompt=False,
            enable_thinking=False,
            add_vision_id=True,
        )
        if pil_images:
            batch = self.processor(
                text=[text], images=pil_images, return_tensors="pt", padding=False
            )
        else:
            batch = self.tokenizer(text, add_special_tokens=False, return_tensors="pt")

        input_tokens = int(batch["input_ids"].shape[-1])
        if input_tokens > self.max_length:
            raise ContextLengthError(
                f"Request has {input_tokens} tokens, exceeding max_length={self.max_length}; "
                "truncation is forbidden"
            )

        positions = (batch["input_ids"][0] == self.marker_id).nonzero().flatten() - 1
        if len(positions) != len(compiled.fields) or bool((positions < 0).any()):
            raise ModelArtifactError("Decision marker count or position mismatch")

        if self.device.type == "cuda":
            torch.cuda.synchronize(self.device)
        start = time.perf_counter()
        with torch.inference_mode():
            batch = batch.to(self.device)
            logits = self.model(
                **batch,
                use_cache=False,
                logits_to_keep=positions.to(self.device),
            ).logits[0]
        if self.device.type == "cuda":
            torch.cuda.synchronize(self.device)
        inference_ms = round((time.perf_counter() - start) * 1000.0, 2)

        answers: dict[str, Any] = {}
        for idx, field_name in enumerate(compiled.fields):
            q_spec = parsed_req.questions[field_name]
            opts = compiled.options[field_name]
            values = [val for val, _ in opts]
            encoded = [
                self.tokenizer.encode(sym, add_special_tokens=False)
                for sym in compiled.symbols[field_name]
            ]
            if any(len(ids) != 1 for ids in encoded):
                raise ModelArtifactError("Candidate symbols must each encode to a single token")
            cand_ids = [ids[0] for ids in encoded]
            cand_logits = logits[idx, cand_ids].float().cpu().tolist()
            probs = calibrate_logits(cand_logits, values, self.temperature)
            best = argmax_lexical(probs)
            answer: dict[str, Any] = {
                "type": q_spec.type,
                "probabilities": probs,
                "confidence": probs[best],
                "decision": best,
                "source": "local",
            }
            if q_spec.type == "choice":
                answer["choice"] = best
            elif q_spec.type == "noul":
                answer["noul"] = probs["yes"]
            elif q_spec.type == "score":
                answer["score"] = sum(float(v) * probs[v] for v in values)
                answer["legend"] = dict(opts)
            answers[field_name] = answer

        raw_response = {
            "model": self.model_name,
            "answers": answers,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": len(answers),
                "decision_count": len(answers),
            },
            "backend": "hf",
            "timing": {"inference_ms": inference_ms},
            "calibration": {
                "method": "temperature-scaling",
                "temperature": self.temperature,
            },
        }
        validated: DecisionResponse = validate_response_against_request(parsed_req, raw_response)
        return validated.model_dump()
