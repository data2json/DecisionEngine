"""Quantize an Intern-Decision checkpoint (HF model name or local path) to FineGrained FP8 (W8A8).

Preserves the source model's chat template, licenses, auxiliary files, and model card (with a
prepended quantization note), and optionally uploads the resulting model to Hugging Face Hub.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import torch
from huggingface_hub import HfApi, hf_hub_download
from torchao.quantization import Float8DynamicActivationFloat8WeightConfig, PerRow
from transformers import (
    AutoProcessor,
    AutoTokenizer,
    Qwen3_5ForConditionalGeneration,
    TorchAoConfig,
)

AUXILIARY_FILES = (
    "chat_template.jinja",
    "LICENSE",
    "LICENSE-QWEN",
    "inference.py",
    "requirements.txt",
)


def _resolve_source_file(
    src: str, filename: str, *, is_local_dir: bool, local_files_only: bool
) -> Path | None:
    if is_local_dir:
        candidate = Path(src) / filename
        return candidate if candidate.is_file() else None
    try:
        resolved = hf_hub_download(
            repo_id=src,
            filename=filename,
            local_files_only=local_files_only,
        )
        return Path(resolved)
    except Exception:
        return None


def _build_quantized_model_card(
    original_readme: str | None,
    *,
    source_repo: str,
    target_repo: str | None,
    modules_to_not_convert: list[str],
) -> str:
    """Copy the original model card, update YAML metadata, and prepend a quantization note."""
    frontmatter = ""
    body = original_readme or f"# {target_repo or source_repo}\n"

    if original_readme and original_readme.startswith("---\n"):
        end_idx = original_readme.find("\n---\n", 4)
        if end_idx != -1:
            raw_fm = original_readme[4:end_idx]
            body = original_readme[end_idx + 5 :].lstrip("\n")
            fm_lines = raw_fm.splitlines()
            new_fm_lines: list[str] = []
            in_tags = False
            has_fp8_tag = False
            has_torchao_tag = False
            has_relation = False
            for line in fm_lines:
                if line.startswith("base_model_relation:"):
                    has_relation = True
                if line.strip() == "- fp8":
                    has_fp8_tag = True
                if line.strip() == "- torchao":
                    has_torchao_tag = True
                if line.startswith("tags:"):
                    in_tags = True
                    new_fm_lines.append(line)
                    continue
                if in_tags and not line.startswith("-") and not line.startswith(" "):
                    if not has_fp8_tag:
                        new_fm_lines.append("- fp8")
                        has_fp8_tag = True
                    if not has_torchao_tag:
                        new_fm_lines.append("- torchao")
                        has_torchao_tag = True
                    in_tags = False
                new_fm_lines.append(line)
            if in_tags:
                if not has_fp8_tag:
                    new_fm_lines.append("- fp8")
                if not has_torchao_tag:
                    new_fm_lines.append("- torchao")
            if not has_relation:
                new_fm_lines.append("base_model_relation: quantized")
            if source_repo and f"- {source_repo}" not in raw_fm and f"base_model: {source_repo}" not in raw_fm:
                # Ensure source_repo is listed under base_model
                for idx, line in enumerate(new_fm_lines):
                    if line.startswith("base_model:"):
                        new_fm_lines.insert(idx + 1, f"- {source_repo}")
                        break
            frontmatter = "---\n" + "\n".join(new_fm_lines) + "\n---\n\n"

    skipped = ", ".join(f"`{m}`" for m in modules_to_not_convert)
    title_line = f"# {target_repo.split('/')[-1]}\n\n" if target_repo else ""
    note = (
        f"{title_line}"
        "> **Quantization Note:** This is a runtime **FP8 (W8A8 Per-Row)** quantized version of "
        f"[`{source_repo}`](https://huggingface.co/{source_repo}), created for DecisionEngine runtime serving.\n"
        ">\n"
        "> - **Method:** TorchAO `TorchAoConfig(Float8DynamicActivationFloat8WeightConfig(granularity=PerRow()))`\n"
        f"> - **Unquantized (BF16) modules:** {skipped}\n"
        "> - **Format:** Safetensors (`safe_serialization=True`) with original `chat_template.jinja`, tokenizer, and processor preserved.\n"
        "> - **Requirements:** `torch`, `torchao`, and `transformers` on FP8-capable GPUs (e.g., Ada / Hopper / Blackwell).\n\n"
        "---\n\n"
    )
    return frontmatter + note + body


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--checkpoint",
        "--model",
        dest="checkpoint",
        required=True,
        type=str,
        help="Hugging Face model ID (e.g. internlm/Intern-Decision-4B) or local checkpoint path.",
    )
    parser.add_argument("--output", required=True, type=Path, help="Output directory for FP8 model.")
    parser.add_argument(
        "--skip-visual",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Skip quantizing model.visual (default: True).",
    )
    parser.add_argument(
        "--allow-download",
        action="store_true",
        default=False,
        help="Allow downloading from Hugging Face Hub if not present in local HF cache.",
    )
    parser.add_argument(
        "--push-to-hub",
        type=str,
        default=None,
        help="Optional Hugging Face repo ID to upload the quantized model to (e.g. essobi/Intern-Decision-4B-FP8).",
    )
    parser.add_argument(
        "--private",
        action="store_true",
        default=False,
        help="Create the Hugging Face Hub repository as private (default: public).",
    )
    args = parser.parse_args()

    local_files_only = not args.allow_download
    checkpoint_path = Path(args.checkpoint)
    is_local_dir = checkpoint_path.exists()
    src = str(checkpoint_path.resolve()) if is_local_dir else args.checkpoint

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)

    modules_to_not_convert = ["lm_head"]
    if args.skip_visual:
        modules_to_not_convert.append("model.visual")

    quant_config = TorchAoConfig(
        Float8DynamicActivationFloat8WeightConfig(granularity=PerRow()),
        modules_to_not_convert=modules_to_not_convert,
    )

    print(f"Loading {src} with TorchAoConfig FP8 PerRow (skip={modules_to_not_convert})...")
    tokenizer = AutoTokenizer.from_pretrained(src, local_files_only=local_files_only)
    processor = AutoProcessor.from_pretrained(src, local_files_only=local_files_only)
    processor.tokenizer = tokenizer

    model = Qwen3_5ForConditionalGeneration.from_pretrained(
        src,
        dtype=torch.bfloat16,
        quantization_config=quant_config,
        device_map="auto",
        local_files_only=local_files_only,
    )
    model.eval()

    print(f"Saving FP8 checkpoint to {out}...")
    model.save_pretrained(out, safe_serialization=True)
    tokenizer.save_pretrained(out)
    processor.save_pretrained(out)

    # Preserve chat_template.jinja, licenses, and auxiliary files from source
    for filename in AUXILIARY_FILES:
        src_file = _resolve_source_file(
            src, filename, is_local_dir=is_local_dir, local_files_only=local_files_only
        )
        if src_file is not None and not (out / filename).exists():
            shutil.copy2(src_file, out / filename)

    # Copy original model card and prepend quantization note
    readme_src = _resolve_source_file(
        src, "README.md", is_local_dir=is_local_dir, local_files_only=local_files_only
    )
    original_readme = readme_src.read_text(encoding="utf-8") if readme_src is not None else None
    card_text = _build_quantized_model_card(
        original_readme,
        source_repo=args.checkpoint,
        target_repo=args.push_to_hub,
        modules_to_not_convert=modules_to_not_convert,
    )
    (out / "README.md").write_text(card_text, encoding="utf-8")
    print(f"Wrote updated model card to {out / 'README.md'}")

    if args.push_to_hub:
        api = HfApi()
        print(f"Creating/ensuring HF repo {args.push_to_hub} (private={args.private})...")
        api.create_repo(
            repo_id=args.push_to_hub,
            repo_type="model",
            private=args.private,
            exist_ok=True,
        )
        print(f"Uploading {out} to https://huggingface.co/{args.push_to_hub} ...")
        api.upload_folder(
            folder_path=str(out),
            repo_id=args.push_to_hub,
            repo_type="model",
            commit_message=f"Upload FP8 PerRow quantized checkpoint from {args.checkpoint}",
        )
        print(f"Uploaded to https://huggingface.co/{args.push_to_hub}")

    print("Done.")


if __name__ == "__main__":
    main()
