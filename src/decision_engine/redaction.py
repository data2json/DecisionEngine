"""PII redaction and data-retention helpers for DecisionEngine."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, delete

from .db.models import DecisionAuditLog, MediaAsset

_PII_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    (re.compile(r"\b(?:\d[ -]*?){13,16}\b"), "[REDACTED_CARD]"),
    (re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"), "[REDACTED_PHONE]"),
    (re.compile(r"\b(?:sk|pk|de|ghp|xoxb)-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_SECRET]"),
]


def is_pii_redaction_enabled(tenant_flag: bool = False) -> bool:
    """Return True if PII redaction is enabled globally via env or for the tenant."""
    env_flag = os.environ.get("DECISION_PII_REDACTION", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    return env_flag or tenant_flag


def redact_text(text: str) -> str:
    """Apply deterministic regex PII redaction to a single string."""
    out = text
    for pattern, replacement in _PII_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_pii(value: Any) -> Any:
    """Recursively redact PII from strings, dicts, and lists."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact_pii(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_pii(v) for v in value]
    return value


def purge_expired_records(session: Session, retention_days: int) -> dict[str, int]:
    """Delete audit logs and media assets older than `retention_days`."""
    if retention_days < 1:
        raise ValueError("retention_days must be >= 1")
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    audit_res = session.exec(
        delete(DecisionAuditLog).where(DecisionAuditLog.created_at < cutoff)  # type: ignore[arg-type]
    )
    media_res = session.exec(
        delete(MediaAsset).where(MediaAsset.created_at < cutoff)  # type: ignore[arg-type]
    )
    session.commit()
    return {
        "retention_days": retention_days,
        "deleted_audit_logs": int(audit_res.rowcount or 0),
        "deleted_media_assets": int(media_res.rowcount or 0),
    }
