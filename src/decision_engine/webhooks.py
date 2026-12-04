"""HMAC-SHA256 signed webhook delivery for DecisionEngine job/pipeline events."""

from __future__ import annotations

import hashlib
import hmac
import json
import urllib.request
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlmodel import Session

from .db.models import WebhookDelivery


def sign_webhook_payload(payload_bytes: bytes, secret: str) -> str:
    """Return `sha256=<hex>` HMAC-SHA256 signature for `payload_bytes`."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(payload_bytes: bytes, secret: str, signature_header: str) -> bool:
    """Constant-time verification of `X-DecisionEngine-Signature`."""
    expected = sign_webhook_payload(payload_bytes, secret)
    return hmac.compare_digest(expected, signature_header.strip())


def deliver_webhook(
    *,
    target_url: str,
    event_type: str,
    payload: dict[str, Any],
    secret: str | None = None,
    timeout_s: float = 5.0,
    session: Session | None = None,
    tenant_id: UUID | None = None,
) -> WebhookDelivery:
    """Deliver a JSON webhook (with optional HMAC-SHA256 signature) and record the attempt."""
    body = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-DecisionEngine-Event": event_type,
    }
    if secret:
        headers["X-DecisionEngine-Signature"] = sign_webhook_payload(body, secret)

    record = WebhookDelivery(
        tenant_id=tenant_id,
        event_type=event_type,
        target_url=target_url,
        payload=payload,
        attempts=1,
    )
    req = urllib.request.Request(target_url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            record.status_code = int(resp.status)
            record.delivered = 200 <= resp.status < 300
            if record.delivered:
                record.delivered_at = datetime.now(UTC)
    except Exception as exc:
        record.delivered = False
        record.error_message = str(exc)

    if session is not None:
        session.add(record)
        session.commit()
        session.refresh(record)
    return record
