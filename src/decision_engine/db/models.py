"""SQLModel database tables for DecisionEngine (PostgreSQL)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, Column, DateTime, Index, Text
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC)


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class DecisionJob(SQLModel, table=True):
    """Async GPU decision job claimed via SELECT ... FOR UPDATE SKIP LOCKED."""

    __tablename__ = "decision_jobs"
    __table_args__ = (
        Index("ix_decision_jobs_status_priority_created", "status", "priority", "created_at"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    status: str = Field(default=JobStatus.PENDING.value, index=True)
    priority: int = Field(default=0)
    request_payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    response_payload: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    error_message: str | None = Field(default=None, sa_column=Column(Text))
    worker_id: str | None = Field(default=None, index=True)
    attempts: int = Field(default=0)
    callback_url: str | None = Field(default=None, sa_column=Column(Text))
    callback_secret: str | None = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    started_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    completed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class DecisionAuditLog(SQLModel, table=True):
    """Append-only audit record for every completed sync or async decision."""

    __tablename__ = "decision_audit_logs"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    job_id: UUID | None = Field(default=None, foreign_key="decision_jobs.id", index=True)
    model: str = Field(index=True)
    request_payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    response_payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    timing: dict[str, float] | None = Field(default=None, sa_column=Column(JSON))
    calibration: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class SchemaRegistry(SQLModel, table=True):
    """Reusable named question schemas / templates."""

    __tablename__ = "schema_registry"

    name: str = Field(primary_key=True)
    version: int = Field(default=1, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    description: str | None = Field(default=None, sa_column=Column(Text))
    questions_schema: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    demo_state: Any | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class ModelConfigRegistry(SQLModel, table=True):
    """Registered checkpoint and calibration configurations."""

    __tablename__ = "model_config_registry"

    name: str = Field(primary_key=True)
    checkpoint_path: str
    temperature: float = Field(default=1.0)
    calibration_hashes: dict[str, str] | None = Field(default=None, sa_column=Column(JSON))
    max_length: int = Field(default=8192)
    is_active: bool = Field(default=False, index=True)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class EvalSample(SQLModel, table=True):
    """Evaluation and calibration dataset entries (ground truth vs predictions)."""

    __tablename__ = "eval_samples"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    dataset_name: str = Field(index=True)
    split: str = Field(default="eval", index=True)
    request_payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    ground_truth: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    prediction: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    model: str | None = Field(default=None, index=True)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class MediaAsset(SQLModel, table=True):
    """Content-addressed image metadata keyed by SHA-256 digest."""

    __tablename__ = "media_assets"

    sha256: str = Field(primary_key=True, max_length=64)
    source_uri: str | None = Field(default=None, sa_column=Column(Text))
    content_type: str
    byte_size: int
    width: int
    height: int
    cache_path: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class GraphStatus(StrEnum):
    DRAFT = "draft"
    STAGED = "staged"
    ACTIVE = "active"
    ARCHIVED = "archived"


class DecisionGraphRecord(SQLModel, table=True):
    """Versioned, persistent Decision Cascade Graph specification."""

    __tablename__ = "decision_graphs"

    name: str = Field(primary_key=True)
    version: int = Field(default=1, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    status: str = Field(default=GraphStatus.DRAFT.value, index=True)
    description: str | None = Field(default=None, sa_column=Column(Text))
    spec_json: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    shadow_version: int | None = Field(default=None)
    shadow_rate: float = Field(default=0.0)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class DecisionGraphRun(SQLModel, table=True):
    """Auditable execution trace of a DecisionGraphSpec run."""

    __tablename__ = "decision_graph_runs"
    __table_args__ = (
        Index("ix_decision_graph_runs_name_version_created", "graph_name", "graph_version", "created_at"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    graph_name: str = Field(index=True)
    graph_version: int = Field(index=True)
    is_shadow: bool = Field(default=False, index=True)
    input_state: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    extracted: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    decisions: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    tool_outputs: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    steps: list[dict[str, Any]] = Field(sa_column=Column(JSON, nullable=False))
    total_ms: float = Field(default=0.0)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class ReviewStatus(StrEnum):
    OPEN = "open"
    APPROVED = "approved"
    OVERRIDDEN = "overridden"


class ReviewTask(SQLModel, table=True):
    """Human-in-the-loop review task created for low-confidence decisions."""

    __tablename__ = "review_tasks"
    __table_args__ = (Index("ix_review_tasks_status_created", "status", "created_at"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    audit_log_id: UUID | None = Field(
        default=None, foreign_key="decision_audit_logs.id", index=True
    )
    graph_run_id: UUID | None = Field(
        default=None, foreign_key="decision_graph_runs.id", index=True
    )
    node_id: str | None = Field(default=None)
    field_name: str = Field(index=True)
    model_decision: str
    confidence: float
    probabilities: dict[str, float] = Field(sa_column=Column(JSON, nullable=False))
    request_payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    status: str = Field(default=ReviewStatus.OPEN.value, index=True)
    reviewer_id: str | None = Field(default=None)
    override_label: str | None = Field(default=None)
    notes: str | None = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    resolved_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )


class ToolKind(StrEnum):
    PYTHON = "python"
    HTTP = "http"
    WORKER = "worker"


class ToolDefinition(SQLModel, table=True):
    """Persistent mapping from a decision tool label to an executable target."""

    __tablename__ = "tool_registry"

    name: str = Field(primary_key=True)
    kind: str = Field(default=ToolKind.PYTHON.value, index=True)
    target: str = Field(sa_column=Column(Text, nullable=False))
    http_method: str = Field(default="GET")
    headers: dict[str, str] | None = Field(default=None, sa_column=Column(JSON))
    params_schema: dict[str, str] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    timeout_s: float = Field(default=10.0)
    max_response_bytes: int = Field(default=262144)
    enabled: bool = Field(default=True, index=True)
    description: str | None = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class ToolJob(SQLModel, table=True):
    """Async CPU tool execution job claimed by decision_engine.tool_worker via SKIP LOCKED."""

    __tablename__ = "tool_jobs"
    __table_args__ = (Index("ix_tool_jobs_status_created", "status", "created_at"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tool_name: str = Field(index=True)
    params: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    status: str = Field(default=JobStatus.PENDING.value, index=True)
    result_payload: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    error_message: str | None = Field(default=None, sa_column=Column(Text))
    worker_id: str | None = Field(default=None, index=True)
    attempts: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    completed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )


class ApiKeyRole(StrEnum):
    VIEWER = "viewer"
    REVIEWER = "reviewer"
    OPERATOR = "operator"
    ADMIN = "admin"


class Tenant(SQLModel, table=True):
    """Multi-tenant organization boundary with PII redaction & retention settings."""

    __tablename__ = "tenants"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str = Field(unique=True, index=True)
    status: str = Field(default="active")
    pii_redaction_enabled: bool = Field(default=False)
    retention_days: int | None = Field(default=None)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class ApiKey(SQLModel, table=True):
    """Hashed tenant-scoped API key with RBAC role."""

    __tablename__ = "api_keys"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tenant_id: UUID = Field(foreign_key="tenants.id", index=True)
    name: str
    key_prefix: str
    key_hash: str = Field(unique=True, index=True)
    role: str = Field(default=ApiKeyRole.OPERATOR.value)
    is_active: bool = Field(default=True)
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    last_used_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )


class WebhookDelivery(SQLModel, table=True):
    """Audit log of outbound HMAC-SHA256 signed webhook deliveries."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (Index("ix_webhook_deliveries_event_created", "event_type", "created_at"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    tenant_id: UUID | None = Field(default=None, index=True)
    event_type: str
    target_url: str = Field(sa_column=Column(Text, nullable=False))
    payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    status_code: int | None = Field(default=None)
    delivered: bool = Field(default=False)
    attempts: int = Field(default=0)
    error_message: str | None = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(
        default_factory=_utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    delivered_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
