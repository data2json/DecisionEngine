#!/usr/bin/env python3
from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

OKR_DIR = Path("docs/okr")
RFC_DIR = Path("docs/rfc")
ADR_DIR = Path("docs/adr")
FILENAME_RE = re.compile(r"^(?P<quarter>\d{4}-Q[1-4])-(?P<num>\d+)-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.md$")
SEQ_FILENAME_RE = re.compile(r"^(?P<num>\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")

IMMUTABLE_STATUSES = {"completed", "cancelled"}
ALLOWED_MUTABLE_KEYS: set[str] = set()


class OkrFrontmatter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., pattern=r"^OKR-\d{4}-Q[1-4]-[1-9]\d*$")
    title: str = Field(..., min_length=5)
    quarter: str = Field(..., pattern=r"^\d{4}-Q[1-4]$")
    status: Literal["draft", "active", "completed", "cancelled"]
    date: dt.date
    owner: str = Field(..., min_length=1)
    key_results: list[str] = Field(..., min_length=1)
    rfcs: list[str] = Field(default_factory=list)
    adrs: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list)

    @field_validator("rfcs", mode="after")
    @classmethod
    def validate_rfc_ids(cls, v: list[str]) -> list[str]:
        for item in v:
            if not re.match(r"^RFC-\d{4}$", item):
                raise ValueError(f"Invalid RFC reference '{item}' (expected RFC-NNNN)")
        if len(set(v)) != len(v):
            raise ValueError("'rfcs' cannot contain duplicate IDs")
        return v

    @field_validator("adrs", mode="before")
    @classmethod
    def coerce_adrs(cls, v: int | list[int] | None) -> list[int]:
        if v is None:
            return []
        return [v] if isinstance(v, int) else v

    @model_validator(mode="after")
    def validate_quarter_alignment(self) -> OkrFrontmatter:
        if len(set(self.adrs)) != len(self.adrs):
            raise ValueError("'adrs' cannot contain duplicate IDs")
        expected_prefix = f"OKR-{self.quarter}-"
        if not self.id.startswith(expected_prefix):
            raise ValueError(f"OKR id '{self.id}' does not match quarter '{self.quarter}'")
        return self


def parse_okr_text(raw: str) -> tuple[OkrFrontmatter, str]:
    normalized = raw.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        raise ValueError("Missing opening YAML frontmatter delimiter '---'")
    parts = normalized.split("\n---\n", 1)
    if len(parts) != 2:
        raise ValueError("Missing closing YAML frontmatter delimiter '---'")
    meta_dict = yaml.safe_load(parts[0][4:]) or {}
    body = parts[1].strip()
    if not body:
        raise ValueError("OKR markdown body cannot be empty")
    return OkrFrontmatter.model_validate(meta_dict), body


def parse_okr(path: Path) -> tuple[OkrFrontmatter, str]:
    return parse_okr_text(path.read_text(encoding="utf-8"))


def verify_base_ref(base_ref: str) -> bool:
    res = subprocess.run(
        ["git", "rev-parse", "--verify", base_ref],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0


def check_immutability(path: Path, base_ref: str, current_meta: OkrFrontmatter, current_body: str) -> list[str]:
    errors: list[str] = []
    res = subprocess.run(
        ["git", "show", f"{base_ref}:{path.as_posix()}"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return errors

    try:
        old_meta, old_body = parse_okr_text(res.stdout)
    except (ValueError, yaml.YAMLError, ValidationError) as exc:
        return [f"{path}: Could not parse base revision at '{base_ref}' -> {exc}"]

    if old_meta.status in IMMUTABLE_STATUSES:
        if current_body != old_body:
            errors.append(f"{path}: Body of '{old_meta.status}' OKR was modified.")
        old_dump = old_meta.model_dump()
        new_dump = current_meta.model_dump()
        for key in old_dump:
            if key not in ALLOWED_MUTABLE_KEYS and old_dump[key] != new_dump[key]:
                errors.append(
                    f"{path}: Immutable frontmatter field '{key}' changed ({old_dump[key]!r} -> {new_dump[key]!r})"
                )
    return errors


def check_deleted_or_renamed(base_ref: str, current_paths: set[str]) -> list[str]:
    errors: list[str] = []
    res = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", base_ref, "--", OKR_DIR.as_posix()],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return errors

    for old_path_str in res.stdout.splitlines():
        old_path = Path(old_path_str)
        if old_path.suffix != ".md" or old_path.name == "0000-template.md":
            continue
        if old_path_str not in current_paths:
            show_res = subprocess.run(
                ["git", "show", f"{base_ref}:{old_path_str}"],
                capture_output=True,
                text=True,
            )
            if show_res.returncode == 0:
                try:
                    old_meta, _ = parse_okr_text(show_res.stdout)
                except (ValueError, yaml.YAMLError, ValidationError):
                    continue
                if old_meta.status in IMMUTABLE_STATUSES:
                    errors.append(f"{old_path_str}: '{old_meta.status}' OKR was deleted or renamed.")
    return errors


def collect_known_rfcs() -> set[str]:
    if not RFC_DIR.exists():
        return set()
    ids: set[str] = set()
    for p in RFC_DIR.glob("*.md"):
        if p.name == "0000-template.md":
            continue
        m = SEQ_FILENAME_RE.match(p.name)
        if m:
            ids.add(f"RFC-{m.group('num')}")
    return ids


def collect_known_adrs() -> set[int]:
    if not ADR_DIR.exists():
        return set()
    ids: set[int] = set()
    for p in ADR_DIR.glob("*.md"):
        if p.name == "0000-template.md":
            continue
        m = SEQ_FILENAME_RE.match(p.name)
        if m:
            ids.add(int(m.group("num")))
    return ids


def main() -> int:
    args = sys.argv[1:]
    skip_git = "--skip-git" in args
    positional = [a for a in args if not a.startswith("--")]
    base_ref = positional[0] if positional else "origin/main"

    if not OKR_DIR.exists():
        print(f"OKR directory {OKR_DIR} not found.", file=sys.stderr)
        return 1

    if not skip_git and not verify_base_ref(base_ref):
        print(
            f"OKR Lint Failed: git base ref '{base_ref}' not found. "
            f"Fetch history or pass a valid ref (or --skip-git for local non-git checks).",
            file=sys.stderr,
        )
        return 1

    errors: list[str] = []
    by_quarter: dict[str, dict[int, tuple[Path, OkrFrontmatter]]] = defaultdict(dict)
    files = sorted(p for p in OKR_DIR.glob("*.md") if p.name != "0000-template.md")
    current_paths = {p.as_posix() for p in files}

    if not skip_git:
        errors.extend(check_deleted_or_renamed(base_ref, current_paths))

    for path in files:
        match = FILENAME_RE.match(path.name)
        if not match:
            errors.append(f"{path}: Filename must match YYYY-QN-N-kebab-case-slug.md")
            continue

        quarter = match.group("quarter")
        file_num = int(match.group("num"))
        if file_num == 0:
            errors.append(f"{path}: Objective number 0 is reserved for template")
            continue

        try:
            meta, body = parse_okr(path)
        except (ValueError, yaml.YAMLError, ValidationError) as exc:
            errors.append(f"{path}: Frontmatter/structure invalid -> {exc}")
            continue

        expected_id = f"OKR-{quarter}-{file_num}"
        if meta.id != expected_id:
            errors.append(f"{path}: Frontmatter id ({meta.id}) != filename prefix ({expected_id})")

        if file_num in by_quarter[quarter]:
            next_num = max(by_quarter[quarter].keys(), default=0) + 1
            errors.append(
                f"{path}: Duplicate OKR {expected_id} (conflicts with {by_quarter[quarter][file_num][0]}). "
                f"Renumber to OKR-{quarter}-{next_num}."
            )
        else:
            by_quarter[quarter][file_num] = (path, meta)

        if not skip_git:
            errors.extend(check_immutability(path, base_ref, meta, body))

    known_rfcs = collect_known_rfcs()
    known_adrs = collect_known_adrs()
    total_records = 0

    for quarter, q_records in sorted(by_quarter.items()):
        total_records += len(q_records)
        expected_ids = list(range(1, len(q_records) + 1))
        actual_ids = sorted(q_records.keys())
        if actual_ids != expected_ids:
            next_num = len(q_records) + 1
            errors.append(
                f"Non-contiguous OKR numbering in {quarter}: expected {expected_ids}, found {actual_ids} "
                f"(next available: OKR-{quarter}-{next_num})"
            )

        for _, (path, meta) in q_records.items():
            for rfc_id in meta.rfcs:
                if rfc_id not in known_rfcs:
                    errors.append(f"{path}: Referenced rfc '{rfc_id}' does not exist in {RFC_DIR}/")
            for adr_id in meta.adrs:
                if adr_id not in known_adrs:
                    errors.append(f"{path}: Referenced ADR-{adr_id:04d} does not exist in {ADR_DIR}/")

    if errors:
        print("OKR Lint Failed:\n" + "\n".join(f"  - {e}" for e in errors), file=sys.stderr)
        return 1

    print(f"OKR Lint Passed: {total_records} records validated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
