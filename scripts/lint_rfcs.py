#!/usr/bin/env python3
from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

RFC_DIR = Path("docs/rfc")
ADR_DIR = Path("docs/adr")
OKR_DIR = Path("docs/okr")
FILENAME_RE = re.compile(r"^(?P<num>\d{4})-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.md$")
OKR_FILENAME_RE = re.compile(r"^(?P<id>\d{4}-Q[1-4]-\d+)-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")

IMMUTABLE_STATUSES = {"accepted", "superseded", "rejected", "withdrawn"}
ALLOWED_MUTABLE_KEYS = {"status", "superseded_by", "adrs"}
ALLOWED_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "accepted": {"accepted", "superseded"},
    "superseded": {"superseded"},
    "rejected": {"rejected"},
    "withdrawn": {"withdrawn"},
}


class RfcFrontmatter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(..., ge=1)
    title: str = Field(..., min_length=5)
    status: Literal["draft", "review", "accepted", "rejected", "superseded", "withdrawn"]
    date: dt.date
    authors: list[str] = Field(..., min_length=1)
    okr: str | None = Field(default=None, pattern=r"^OKR-\d{4}-Q[1-4]-\d+$")
    adrs: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list)
    supersedes: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list)
    superseded_by: int | None = Field(default=None, ge=1)

    @field_validator("supersedes", "adrs", mode="before")
    @classmethod
    def coerce_int_list(cls, v: int | list[int] | None) -> list[int]:
        if v is None:
            return []
        return [v] if isinstance(v, int) else v

    @model_validator(mode="after")
    def validate_status_links(self) -> RfcFrontmatter:
        if len(set(self.supersedes)) != len(self.supersedes):
            raise ValueError("'supersedes' cannot contain duplicate IDs")
        if len(set(self.adrs)) != len(self.adrs):
            raise ValueError("'adrs' cannot contain duplicate IDs")
        if self.status == "superseded" and self.superseded_by is None:
            raise ValueError("status 'superseded' requires 'superseded_by' to be set")
        if self.status != "superseded" and self.superseded_by is not None:
            raise ValueError("'superseded_by' can only be set when status is 'superseded'")
        if self.id in self.supersedes or self.superseded_by == self.id:
            raise ValueError("RFC cannot supersede itself")
        return self


def parse_rfc_text(raw: str) -> tuple[RfcFrontmatter, str]:
    normalized = raw.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        raise ValueError("Missing opening YAML frontmatter delimiter '---'")
    parts = normalized.split("\n---\n", 1)
    if len(parts) != 2:
        raise ValueError("Missing closing YAML frontmatter delimiter '---'")
    meta_dict = yaml.safe_load(parts[0][4:]) or {}
    body = parts[1].strip()
    if not body:
        raise ValueError("RFC markdown body cannot be empty")
    return RfcFrontmatter.model_validate(meta_dict), body


def parse_rfc(path: Path) -> tuple[RfcFrontmatter, str]:
    return parse_rfc_text(path.read_text(encoding="utf-8"))


def verify_base_ref(base_ref: str) -> bool:
    res = subprocess.run(
        ["git", "rev-parse", "--verify", base_ref],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0


def check_immutability(path: Path, base_ref: str, current_meta: RfcFrontmatter, current_body: str) -> list[str]:
    errors: list[str] = []
    res = subprocess.run(
        ["git", "show", f"{base_ref}:{path.as_posix()}"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return errors

    try:
        old_meta, old_body = parse_rfc_text(res.stdout)
    except (ValueError, yaml.YAMLError, ValidationError) as exc:
        return [f"{path}: Could not parse base revision at '{base_ref}' -> {exc}"]

    if old_meta.status in IMMUTABLE_STATUSES:
        if current_body != old_body:
            errors.append(
                f"{path}: Body of '{old_meta.status}' RFC was modified. Create a new RFC that supersedes it instead."
            )
        allowed_next = ALLOWED_STATUS_TRANSITIONS[old_meta.status]
        if current_meta.status not in allowed_next:
            errors.append(
                f"{path}: Disallowed status transition '{old_meta.status}' -> '{current_meta.status}' "
                f"(allowed: {sorted(allowed_next)})"
            )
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
        ["git", "ls-tree", "-r", "--name-only", base_ref, "--", RFC_DIR.as_posix()],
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
                    old_meta, _ = parse_rfc_text(show_res.stdout)
                except (ValueError, yaml.YAMLError, ValidationError):
                    continue
                if old_meta.status in IMMUTABLE_STATUSES:
                    errors.append(
                        f"{old_path_str}: '{old_meta.status}' RFC was deleted or renamed. "
                        f"Keep it intact and create a superseding RFC instead."
                    )
    return errors


def collect_known_adrs() -> set[int]:
    if not ADR_DIR.exists():
        return set()
    ids: set[int] = set()
    for p in ADR_DIR.glob("*.md"):
        if p.name == "0000-template.md":
            continue
        m = FILENAME_RE.match(p.name)
        if m:
            ids.add(int(m.group("num")))
    return ids


def collect_known_okrs() -> set[str]:
    if not OKR_DIR.exists():
        return set()
    ids: set[str] = set()
    for p in OKR_DIR.glob("*.md"):
        if p.name == "0000-template.md":
            continue
        m = OKR_FILENAME_RE.match(p.name)
        if m:
            ids.add(f"OKR-{m.group('id')}")
    return ids


def main() -> int:
    args = sys.argv[1:]
    skip_git = "--skip-git" in args
    positional = [a for a in args if not a.startswith("--")]
    base_ref = positional[0] if positional else "origin/main"

    if not RFC_DIR.exists():
        print(f"RFC directory {RFC_DIR} not found.", file=sys.stderr)
        return 1

    if not skip_git and not verify_base_ref(base_ref):
        print(
            f"RFC Lint Failed: git base ref '{base_ref}' not found. "
            f"Fetch history or pass a valid ref (or --skip-git for local non-git checks).",
            file=sys.stderr,
        )
        return 1

    errors: list[str] = []
    records: dict[int, tuple[Path, RfcFrontmatter]] = {}
    files = sorted(p for p in RFC_DIR.glob("*.md") if p.name != "0000-template.md")
    current_paths = {p.as_posix() for p in files}

    if not skip_git:
        errors.extend(check_deleted_or_renamed(base_ref, current_paths))

    for path in files:
        match = FILENAME_RE.match(path.name)
        if not match:
            errors.append(f"{path}: Filename must match NNNN-kebab-case-slug.md")
            continue

        file_num = int(match.group("num"))
        if file_num == 0:
            errors.append(f"{path}: Number 0000 is reserved for template")
            continue

        try:
            meta, body = parse_rfc(path)
        except (ValueError, yaml.YAMLError, ValidationError) as exc:
            errors.append(f"{path}: Frontmatter/structure invalid -> {exc}")
            continue

        if meta.id != file_num:
            errors.append(f"{path}: Frontmatter id ({meta.id}) != filename prefix ({file_num:04d})")

        if file_num in records:
            next_id = max(records.keys(), default=0) + 1
            errors.append(
                f"{path}: Duplicate RFC number {file_num:04d} (conflicts with {records[file_num][0]}). "
                f"Renumber to {next_id:04d}."
            )
        else:
            records[file_num] = (path, meta)

        if not skip_git:
            errors.extend(check_immutability(path, base_ref, meta, body))

    expected_ids = list(range(1, len(records) + 1))
    actual_ids = sorted(records.keys())
    if actual_ids != expected_ids:
        next_id = len(records) + 1
        errors.append(
            f"Non-contiguous RFC numbering: expected {expected_ids}, found {actual_ids} "
            f"(next available sequential ID after fixing gaps: {next_id:04d})"
        )

    known_adrs = collect_known_adrs()
    known_okrs = collect_known_okrs()

    for rfc_id, (path, meta) in records.items():
        if meta.okr is not None and meta.okr not in known_okrs:
            errors.append(f"{path}: Referenced okr '{meta.okr}' does not exist in {OKR_DIR}/")
        for adr_id in meta.adrs:
            if adr_id not in known_adrs:
                errors.append(f"{path}: Referenced ADR-{adr_id:04d} does not exist in {ADR_DIR}/")

        if meta.superseded_by is not None:
            target = records.get(meta.superseded_by)
            if not target:
                errors.append(f"{path}: superseded_by={meta.superseded_by} does not exist")
            elif rfc_id not in target[1].supersedes:
                errors.append(
                    f"{path}: superseded_by={meta.superseded_by}, but {target[0]} does not list {rfc_id} in 'supersedes'"
                )

        for old_id in meta.supersedes:
            target = records.get(old_id)
            if not target:
                errors.append(f"{path}: supersedes={old_id} does not exist")
            else:
                target_path, target_meta = target
                if meta.status == "accepted" and target_meta.status != "superseded":
                    errors.append(f"{path}: supersedes {target_path}, which still has status '{target_meta.status}'")
                if target_meta.status == "superseded" and target_meta.superseded_by != rfc_id:
                    errors.append(
                        f"{path}: supersedes {target_path}, but its superseded_by is {target_meta.superseded_by!r}"
                    )

    if errors:
        print("RFC Lint Failed:\n" + "\n".join(f"  - {e}" for e in errors), file=sys.stderr)
        return 1

    print(f"RFC Lint Passed: {len(records)} records validated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
