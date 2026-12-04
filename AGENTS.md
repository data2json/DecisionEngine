# AGENTS.md — DecisionEngine Agent Operating Guide

This repository uses append-only, machine-validated governance documents (**OKRs**, **RFCs**, and **ADRs**) so multiple autonomous agents can work in parallel git worktrees and open pull requests without colliding or corrupting decision history.

---

## 1. Repository Layout

- `ARCHITECTURE.md`, `ABI_SPEC.md`, `DATA_MODELS.md` — Core system specifications.
- `ADR.md` — Human-readable index of ADRs (source of truth is `docs/adr/`).
- `docs/okr/` — Quarterly Objectives & Key Results (`YYYY-QN-N-kebab-case.md`).
- `docs/rfc/` — Request for Comments design proposals (`NNNN-kebab-case.md`).
- `docs/adr/` — Architecture Decision Records (`NNNN-kebab-case.md`).
- `scripts/lint_okrs.py`, `scripts/lint_rfcs.py`, `scripts/lint_adrs.py` — CI-enforced validators.
- `.github/workflows/docs-lint.yml` — GitHub Actions workflow enforcing all invariants on PRs and pushes to `main`.

---

## 2. Parallel Worktree & PR Workflow

When working in parallel with other agents:

1. **Always branch from an up-to-date `origin/main`** in your own git worktree:
   ```bash
   git fetch origin
   git worktree add ../DecisionEngine-<task> -b <agent>/<task> origin/main
   ```
2. **Claim the next sequential ID** by checking the highest existing file in `docs/adr/`, `docs/rfc/`, or `docs/okr/` on `origin/main`.
3. **If another agent's PR merges first and causes an ID collision:**
   - Rebase onto `origin/main`: `git fetch origin && git rebase origin/main`
   - Run the linters; they will report the exact collision and the next available ID.
   - Rename your new file(s), update the frontmatter `id` (and any `supersedes` / `superseded_by` / `rfcs` / `adrs` cross-links pointing to it), and re-run the linters.
4. **Never force-push or rewrite `main`.** All changes must go through a PR that passes `docs-lint`.

---

## 3. Governance Document Rules

Always start from the corresponding template (`0000-template.md`) and never modify or delete `0000-template.md`.

### ADRs (`docs/adr/`)
- **Filename:** `NNNN-kebab-case-slug.md` (contiguous `0001..N`, no gaps or duplicates).
- **Frontmatter:** `id`, `title`, `status` (`proposed | accepted | rejected | deprecated | superseded`), `date` (`YYYY-MM-DD`), `deciders` (non-empty list). Optional: `okr` (`OKR-YYYY-QN-N`), `rfc` (`RFC-NNNN`), `supersedes`, `superseded_by`.
- **Immutability:** Once an ADR is `accepted`, `superseded`, or `deprecated`, **do not edit its body, delete it, rename it, or revert its status**.
- **Superseding:** To change an accepted decision, create a new ADR (e.g., `0007-...md`) with `supersedes: [2]`, and in the same PR update `0002-...md` frontmatter **only** to set `status: superseded` and `superseded_by: 7`.

### RFCs (`docs/rfc/`)
- **Filename:** `NNNN-kebab-case-slug.md` (contiguous `0001..N`).
- **Frontmatter:** `id`, `title`, `status` (`draft | review | accepted | rejected | superseded | withdrawn`), `date`, `authors` (non-empty list). Optional: `okr`, `adrs`, `supersedes`, `superseded_by`.
- **Immutability:** Once `accepted`, `superseded`, `rejected`, or `withdrawn`, **do not edit the body, delete, or rename it**. Only `status` (`accepted -> superseded`), `superseded_by`, and `adrs` links may be updated.

### OKRs (`docs/okr/`)
- **Filename:** `YYYY-QN-N-kebab-case-slug.md` (contiguous `1..N` per quarter, matching `id: OKR-YYYY-QN-N`).
- **Frontmatter:** `id`, `title`, `quarter` (`YYYY-QN`), `status` (`draft | active | completed | cancelled`), `date`, `owner`, `key_results` (non-empty list). Optional: `rfcs`, `adrs`.
- **Immutability:** Once `completed` or `cancelled`, **do not edit, delete, or rename it**.

### Cross-Document Links
- Every referenced `okr`, `rfc`, or `adr` ID in frontmatter **must exist** in its corresponding `docs/` directory (or be added in the same PR). Do not invent placeholder IDs.

---

## 4. Required Pre-PR Verification

Before opening or updating a PR, run all three linters against `origin/main`:

```bash
uv run --with 'pydantic>=2,<3' --with 'pyyaml>=6,<7' python scripts/lint_adrs.py origin/main
uv run --with 'pydantic>=2,<3' --with 'pyyaml>=6,<7' python scripts/lint_rfcs.py origin/main
uv run --with 'pydantic>=2,<3' --with 'pyyaml>=6,<7' python scripts/lint_okrs.py origin/main
```

All three commands must exit `0` before requesting review or merging.
