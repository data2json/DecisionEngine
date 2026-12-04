#!/usr/bin/env python3
"""CI-enforced static + semantic linter for .de pipelines and Markdown snippets."""

from __future__ import annotations

import sys
from pathlib import Path

from decision_engine.cli import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGETS = [
    str(ROOT / "examples" / "dsl"),
    str(ROOT / "HOW_TO_WRITE_DSL.md"),
    str(ROOT / "README.md"),
    str(ROOT / "talk"),
]


def main(argv: list[str] | None = None) -> int:
    targets = argv if argv is not None else sys.argv[1:]
    if not targets:
        targets = [p for p in DEFAULT_TARGETS if Path(p).exists()]
    return cli_main(["validate", "--check-tools", "--strict", "--markdown", *targets])


if __name__ == "__main__":
    raise SystemExit(main())
