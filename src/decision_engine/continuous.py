"""High-throughput, zero-copy-staged continuous batching engine for Intern-Decision.

Because Intern-Decision is single-pass prefill-only (no KV-cache or multi-step
decoding), continuous batching is an async dynamic-batching scheduler that:
  1. Overlaps CPU tokenization (ThreadPoolExecutor) with GPU forward passes.
  2. Drains incoming tokenized requests up to a token budget / batch size /
     max-wait deadline and sorts each batch by sequence length to minimize padding.
  3. Reuses pre-allocated pinned CPU and GPU staging buffers (zero per-batch
     malloc/free, async non_blocking H2D copies via tensor views).
  4. Gathers only <decision> hidden states before lm_head, then slices legal
     candidate token IDs, applies temperature scaling, and runs softmax on GPU
     so only a tiny float32 probability vector is transferred D2H.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import torch

from decision_engine.alignment import validate_response_against_request
from decision_engine.compiler import extract_options
from decision_engine.errors import ModelArtifactError
from decision_engine.models import DecisionRequest, argmax_lexical


@dataclass
class _PreparedItem:
    request: DecisionRequest
    compiled: Any
    input_ids: torch.Tensor  # 1D CPU long tensor
    positions: list[int]
    field_specs: list[tuple[str, str, list[tuple[str, str]], list[int]]]
    has_images: bool
    future: Future[dict[str, Any]]
    enqueue_time: float


class _StagingBuffers:
    """Pre-allocated pinned-CPU and device flat buffers (zero-copy contiguous views)."""

    def __init__(
        self,
        device: torch.device,
        max_batch_size: int,
        initial_seq_len: int = 1024,
        seq_bucket: int = 256,
    ) -> None:
        self.device = device
        self.pin = device.type == "cuda"
        self.max_batch_size = max_batch_size
        self.seq_bucket = max(1, seq_bucket)
        self.seq_cap = initial_seq_len
        self.elem_cap = max_batch_size * initial_seq_len
        self.dec_cap = max(max_batch_size * 8, 64)
        self._alloc_seq(self.elem_cap)
        self._alloc_dec(self.dec_cap)

    def _alloc_seq(self, elems: int) -> None:
        self.elem_cap = elems
        self.cpu_ids = torch.empty(elems, dtype=torch.long, pin_memory=self.pin)
        self.gpu_ids = torch.empty(elems, dtype=torch.long, device=self.device)

    def _alloc_dec(self, n: int) -> None:
        self.dec_cap = n
        self.cpu_bidx = torch.empty(n, dtype=torch.long, pin_memory=self.pin)
        self.cpu_pidx = torch.empty(n, dtype=torch.long, pin_memory=self.pin)
        self.gpu_bidx = torch.empty(n, dtype=torch.long, device=self.device)
        self.gpu_pidx = torch.empty(n, dtype=torch.long, device=self.device)

    def stage_batch(
        self,
        items: list[_PreparedItem],
        pad_id: int,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, list[int]]:
        batch_size = len(items)
        raw_max_len = max(item.input_ids.numel() for item in items)
        bucket_len = ((raw_max_len + self.seq_bucket - 1) // self.seq_bucket) * self.seq_bucket
        if bucket_len > self.seq_cap:
            self.seq_cap = max(bucket_len, self.seq_cap * 2)
        needed_elems = batch_size * bucket_len
        if needed_elems > self.elem_cap:
            self._alloc_seq(max(needed_elems, self.elem_cap * 2))

        total_dec = sum(len(item.positions) for item in items)
        if total_dec > self.dec_cap:
            self._alloc_dec(max(total_dec, self.dec_cap * 2))

        ids_view = self.cpu_ids[:needed_elems].view(batch_size, bucket_len)
        ids_view.fill_(pad_id)

        bidx_view = self.cpu_bidx[:total_dec]
        pidx_view = self.cpu_pidx[:total_dec]

        counts: list[int] = []
        offset = 0
        for b, item in enumerate(items):
            seq_len = item.input_ids.numel()
            ids_view[b, :seq_len].copy_(item.input_ids)
            n_pos = len(item.positions)
            counts.append(n_pos)
            bidx_view[offset : offset + n_pos].fill_(b)
            for k, p in enumerate(item.positions):
                pidx_view[offset + k] = p
            offset += n_pos

        gpu_ids = self.gpu_ids[:needed_elems].view(batch_size, bucket_len)
        gpu_bidx = self.gpu_bidx[:total_dec]
        gpu_pidx = self.gpu_pidx[:total_dec]

        gpu_ids.copy_(ids_view, non_blocking=self.pin)
        gpu_bidx.copy_(bidx_view, non_blocking=self.pin)
        gpu_pidx.copy_(pidx_view, non_blocking=self.pin)
        return gpu_ids, gpu_bidx, gpu_pidx, counts


class ContinuousBatchEngine:
    """Async/sync continuous batching wrapper around HFDecisionEngine."""

    def __init__(
        self,
        engine: Any,
        *,
        max_batch_size: int = 8,
        max_batch_tokens: int = 4096,
        max_wait_ms: float = 15.0,
        tokenize_workers: int = 1,
        initial_seq_len: int = 1024,
        seq_bucket: int = 64,
    ) -> None:
        if max_batch_size < 1:
            raise ValueError("max_batch_size must be >= 1")
        if max_batch_tokens < 1:
            raise ValueError("max_batch_tokens must be >= 1")
        if max_wait_ms < 0:
            raise ValueError("max_wait_ms must be >= 0")

        self.engine = engine
        self.tokenizer = engine.tokenizer
        self.model_name = getattr(engine, "model_name", "Intern-Decision")
        self.temperature = float(getattr(engine, "temperature", 1.0))
        self.max_batch_size = max_batch_size
        self.max_batch_tokens = max_batch_tokens
        self.max_wait_s = max_wait_ms / 1000.0

        self.device = getattr(engine, "device", torch.device("cpu"))
        self._stream = torch.cuda.Stream(device=self.device) if self.device.type == "cuda" else None
        pad_id = getattr(self.tokenizer, "pad_token_id", None)
        if pad_id is None:
            pad_id = getattr(self.tokenizer, "eos_token_id", None)
        self.pad_id = 0 if pad_id is None else int(pad_id)

        self._buffers = _StagingBuffers(
            self.device, max_batch_size, initial_seq_len, seq_bucket=seq_bucket
        )
        self._ready_queue: queue.Queue[_PreparedItem | None] = queue.Queue()
        self._tok_pool = ThreadPoolExecutor(
            max_workers=tokenize_workers, thread_name_prefix="cb-tok"
        )
        self._closed = False
        self._lock = threading.Lock()
        self._stats = {"batches": 0, "requests": 0, "tokens": 0}
        self._worker = threading.Thread(target=self._gpu_loop, name="cb-gpu", daemon=True)
        self._worker.start()

    @property
    def stats(self) -> dict[str, int]:
        return dict(self._stats)

    def __enter__(self) -> ContinuousBatchEngine:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._tok_pool.shutdown(wait=True)
        self._ready_queue.put(None)
        self._worker.join()

    def _prepare(
        self,
        row: DecisionRequest | dict[str, Any],
        fut: Future[dict[str, Any]],
        enqueue_time: float,
    ) -> None:
        try:
            parsed_req = (
                row
                if isinstance(row, DecisionRequest)
                else DecisionRequest.model_validate(row)
            )
            if parsed_req.images:
                item = _PreparedItem(
                    request=parsed_req,
                    compiled=None,
                    input_ids=torch.empty(0, dtype=torch.long),
                    positions=[],
                    field_specs=[],
                    has_images=True,
                    future=fut,
                    enqueue_time=enqueue_time,
                )
                self._ready_queue.put(item)
                return

            compiled, batch, positions = self.engine.encode_text(parsed_req)
            field_specs = []
            for field in compiled.fields:
                q_spec = parsed_req.questions[field]
                options = extract_options(q_spec)
                encoded = [
                    self.tokenizer.encode(s, add_special_tokens=False)
                    for s in compiled.symbols[field]
                ]
                if any(len(ids) != 1 for ids in encoded):
                    raise ModelArtifactError("Candidate symbols must each encode to a single token")
                cand_ids = [ids[0] for ids in encoded]
                field_specs.append((field, q_spec.type, options, cand_ids))

            item = _PreparedItem(
                request=parsed_req,
                compiled=compiled,
                input_ids=batch["input_ids"][0].contiguous(),
                positions=positions.tolist(),
                field_specs=field_specs,
                has_images=False,
                future=fut,
                enqueue_time=enqueue_time,
            )
            self._ready_queue.put(item)
        except Exception as exc:
            if not fut.done():
                fut.set_exception(exc)

    def submit(self, row: DecisionRequest | dict[str, Any]) -> Future[dict[str, Any]]:
        with self._lock:
            if self._closed:
                raise RuntimeError("ContinuousBatchEngine is closed")
            fut: Future[dict[str, Any]] = Future()
            self._tok_pool.submit(self._prepare, row, fut, time.perf_counter())
            return fut

    def predict_sync(self, row: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        return self.submit(row).result()

    async def predict(self, row: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        return await asyncio.wrap_future(self.submit(row), loop=loop)

    def predict_many(self, rows: list[DecisionRequest | dict[str, Any]]) -> list[dict[str, Any]]:
        futs = [self.submit(row) for row in rows]
        return [f.result() for f in futs]

    def _drain_batch(self) -> list[_PreparedItem] | None:
        first = self._ready_queue.get()
        if first is None:
            return None
        if first.has_images:
            return [first]

        batch = [first]
        max_len = first.input_ids.numel()
        deadline = time.perf_counter() + self.max_wait_s

        while len(batch) < self.max_batch_size:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                try:
                    nxt = self._ready_queue.get_nowait()
                except queue.Empty:
                    break
            else:
                try:
                    nxt = self._ready_queue.get(timeout=remaining)
                except queue.Empty:
                    break

            if nxt is None:
                self._ready_queue.put(None)
                break
            if nxt.has_images:
                self._ready_queue.put(nxt)
                break

            cand_max_len = max(max_len, nxt.input_ids.numel())
            if cand_max_len * (len(batch) + 1) > self.max_batch_tokens:
                self._ready_queue.put(nxt)
                break
            batch.append(nxt)
            max_len = cand_max_len

        return batch

    @torch.inference_mode()
    def _run_text_batch(self, items: list[_PreparedItem]) -> None:
        ordered = sorted(items, key=lambda it: it.input_ids.numel())
        stream_ctx = (
            torch.cuda.stream(self._stream)
            if self._stream is not None
            else torch.inference_mode()
        )
        with stream_ctx:
            gpu_ids, gpu_bidx, gpu_pidx, _ = self._buffers.stage_batch(ordered, self.pad_id)

            if self._stream is not None:
                self._stream.synchronize()
            elif self.device.type == "cuda":
                torch.cuda.synchronize(self.device)
            start = time.perf_counter()

            # Right-padding in a purely causal model cannot affect earlier positions;
            # omitting attention_mask avoids zero-row NaNs in PerRow FP8 activation scaling.
            if gpu_ids.shape[0] > 1:
                torch._dynamo.mark_dynamic(gpu_ids, 0)
            torch._dynamo.mark_dynamic(gpu_ids, 1)
            hidden = self.engine.model.model(input_ids=gpu_ids, use_cache=False).last_hidden_state
            gathered = hidden[gpu_bidx, gpu_pidx]
            all_logits = self.engine.model.lm_head(gathered)

            probs_cpu_per_decision: list[list[float]] = []
            dec_idx = 0
            for item in ordered:
                for _, _, _, cand_ids in item.field_specs:
                    row_logits = all_logits[dec_idx, cand_ids].float()
                    if self.temperature != 1.0:
                        row_logits = row_logits / self.temperature
                    probs_cpu_per_decision.append(torch.softmax(row_logits, dim=-1).cpu().tolist())
                    dec_idx += 1

            if self._stream is not None:
                self._stream.synchronize()
            elif self.device.type == "cuda":
                torch.cuda.synchronize(self.device)
            per_row_ms = ((time.perf_counter() - start) * 1000.0) / len(ordered)

        self._stats["batches"] += 1
        self._stats["requests"] += len(ordered)
        self._stats["tokens"] += int(gpu_ids.numel())

        dec_cursor = 0
        for item in ordered:
            answers: dict[str, Any] = {}
            for field, kind, options, _ in item.field_specs:
                values = [value for value, _ in options]
                probabilities = probs_cpu_per_decision[dec_cursor]
                dec_cursor += 1
                probs = dict(zip(values, probabilities, strict=True))
                best = argmax_lexical(probs)
                answer: dict[str, Any] = {
                    "type": kind,
                    "probabilities": probs,
                    "confidence": probs[best],
                    "decision": best,
                    "source": "local",
                }
                if kind == "noul":
                    answer["noul"] = probs["yes"]
                elif kind == "score":
                    answer["score"] = sum(float(value) * probs[value] for value in values)
                    answer["legend"] = dict(options)
                else:
                    answer["choice"] = best
                answers[field] = answer

            raw_result: dict[str, Any] = {
                "model": self.model_name,
                "answers": answers,
                "usage": {
                    "input_tokens": int(item.input_ids.numel()),
                    "output_tokens": len(answers),
                    "decision_count": len(answers),
                },
                "backend": "hf",
                "timing": {"inference_ms": round(per_row_ms, 2)},
                "calibration": {
                    "method": "temperature-scaling",
                    "temperature": self.temperature,
                },
            }
            try:
                validated = validate_response_against_request(item.request, raw_result)
                if not item.future.done():
                    item.future.set_result(validated.model_dump())
            except Exception as exc:
                if not item.future.done():
                    item.future.set_exception(exc)

    def _gpu_loop(self) -> None:
        while True:
            items = self._drain_batch()
            if items is None:
                break
            if len(items) == 1 and items[0].has_images:
                item = items[0]
                try:
                    result = self.engine.predict(item.request)
                    self._stats["batches"] += 1
                    self._stats["requests"] += 1
                    if not item.future.done():
                        item.future.set_result(result)
                except Exception as exc:
                    if not item.future.done():
                        item.future.set_exception(exc)
                continue

            try:
                self._run_text_batch(items)
            except Exception as exc:
                for item in items:
                    if not item.future.done():
                        item.future.set_exception(exc)
