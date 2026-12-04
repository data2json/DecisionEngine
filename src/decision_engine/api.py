"""FastAPI HTTP service exposing sync /predict, async /jobs, and /media/upload."""

from __future__ import annotations

import hashlib
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import Engine, func
from sqlmodel import Session, select

from decision_engine.db.models import (
    ApiKey,
    ApiKeyRole,
    DecisionAuditLog,
    DecisionGraphRecord,
    DecisionGraphRun,
    DecisionJob,
    EvalSample,
    GraphStatus,
    ModelConfigRegistry,
    ReviewStatus,
    ReviewTask,
    Tenant,
    ToolDefinition,
    ToolJob,
    ToolKind,
    WebhookDelivery,
)
from decision_engine.db.queue import enqueue_job
from decision_engine.db.session import create_db_engine
from decision_engine.dsl import compile_dsl
from decision_engine.errors import (
    ContextLengthError,
    DecisionEngineError,
    MediaError,
    RequestValidationError,
    SchemaAlignmentError,
)
from decision_engine.graph import (
    DecisionGraphSpec,
    GraphRunner,
    GraphRunTrace,
    ToolRegistry,
    to_mermaid,
)
from decision_engine.media import ContentAddressedMediaStore
from decision_engine.models import DecisionRequest, DecisionResponse
from decision_engine.redaction import is_pii_redaction_enabled, purge_expired_records, redact_pii
from decision_engine.telemetry import compare_decision_maps, start_span
from decision_engine.tools import invoke_code_tool, list_code_tools
from decision_engine.webhooks import deliver_webhook


class Predictor(Protocol):
    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]: ...


class JobSubmitResponse(BaseModel):
    job_id: UUID
    status: str


class JobStatusResponse(BaseModel):
    job_id: UUID
    status: str
    priority: int = 0
    attempts: int = 0
    created_at: datetime | None = None
    completed_at: datetime | None = None
    response: dict[str, Any] | None = None
    error: str | None = None


class AuditLogResponse(BaseModel):
    id: UUID
    job_id: UUID | None
    model: str
    request_payload: dict[str, Any]
    response_payload: dict[str, Any]
    timing: dict[str, float] | None
    calibration: dict[str, Any] | None
    created_at: datetime


class SchemaInvokeRequest(BaseModel):
    state: str | dict[str, Any]
    images: list[str] | None = None
    priority: int = 0


class GraphRunInlineRequest(BaseModel):
    graph: DecisionGraphSpec
    state: str | dict[str, Any]
    images: list[str] | None = None


class GraphRunNamedRequest(BaseModel):
    state: str | dict[str, Any]
    images: list[str] | None = None


class GraphRecordResponse(BaseModel):
    name: str
    version: int
    status: str
    description: str | None
    spec_json: dict[str, Any]
    created_at: datetime


class GraphPromoteRequest(BaseModel):
    target_status: GraphStatus = GraphStatus.ACTIVE


class GraphReplayRequest(BaseModel):
    source_version: int | None = None
    limit: int = Field(default=50, ge=1, le=500)
    replay_recorded_tools: bool = True


class TenantCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    pii_redaction_enabled: bool = False
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    role: ApiKeyRole = ApiKeyRole.OPERATOR


class RetentionPurgeRequest(BaseModel):
    retention_days: int = Field(ge=1, le=3650)


class ShadowConfigRequest(BaseModel):
    shadow_version: int | None = Field(default=None, ge=1)
    shadow_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class WebhookTestRequest(BaseModel):
    target_url: str
    secret: str | None = None
    event_type: str = "decision.test"
    payload: dict[str, Any] = Field(default_factory=lambda: {"ping": True})


class DslCompileRequest(BaseModel):
    dsl: str = Field(min_length=1)


class PipelineAutoTestRequest(BaseModel):
    dataset_name: str | None = None
    limit: int = Field(default=50, ge=1, le=500)
    min_accuracy: float = Field(default=0.80, ge=0.0, le=1.0)
    auto_promote: bool = False


class GraphReplayDiff(BaseModel):
    source_run_id: UUID
    node_id: str
    field: str
    baseline_decision: Any
    candidate_decision: Any


class GraphReplayResponse(BaseModel):
    graph_name: str
    candidate_version: int
    source_version: int | None
    replayed_runs: int
    compared_fields: int
    agreement_rate: float
    avg_baseline_ms: float
    avg_candidate_ms: float
    diffs: list[GraphReplayDiff]


class ReviewTaskResponse(BaseModel):
    id: UUID
    audit_log_id: UUID | None
    graph_run_id: UUID | None
    node_id: str | None
    field_name: str
    model_decision: str
    confidence: float
    probabilities: dict[str, float]
    request_payload: dict[str, Any]
    status: str
    reviewer_id: str | None
    override_label: str | None
    notes: str | None
    created_at: datetime
    resolved_at: datetime | None


class ReviewResolveRequest(BaseModel):
    action: Literal["approve", "override"]
    override_label: str | None = None
    reviewer_id: str | None = None
    notes: str | None = None


class ToolDefinitionCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    kind: ToolKind = ToolKind.PYTHON
    target: str = Field(min_length=1)
    http_method: str = "GET"
    headers: dict[str, str] | None = None
    params_schema: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=10.0, gt=0.0, le=120.0)
    max_response_bytes: int = Field(default=262144, ge=1024, le=10485760)
    enabled: bool = True
    description: str | None = None


class ToolDefinitionResponse(BaseModel):
    name: str
    kind: str
    target: str
    http_method: str
    headers: dict[str, str] | None
    params_schema: dict[str, str]
    timeout_s: float
    max_response_bytes: int
    enabled: bool
    description: str | None
    created_at: datetime


class ToolTestRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class RecalibrateRequest(BaseModel):
    dataset_name: str | None = None
    apply_to_active_model: bool = False


class RecalibrateResponse(BaseModel):
    num_fields: int
    current_temperature: float
    fitted_temperature: float
    before: dict[str, float]
    after: dict[str, float]
    applied_model: str | None = None


class MediaUploadResponse(BaseModel):
    sha256: str
    content_type: str
    byte_size: int
    width: int
    height: int


class SchemaCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    description: str | None = None
    questions_schema: dict[str, Any]
    demo_state: str | dict[str, Any] | None = None


class SchemaRecordResponse(BaseModel):
    name: str
    version: int
    description: str | None
    questions_schema: dict[str, Any]
    demo_state: Any | None = None
    created_at: datetime


class ModelConfigCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    checkpoint_path: str = Field(min_length=1)
    temperature: float = Field(default=1.0, gt=0.0)
    calibration_hashes: dict[str, str] | None = None
    max_length: int = Field(default=8192, ge=1, le=8192)
    is_active: bool = False


class ModelConfigResponse(BaseModel):
    name: str
    checkpoint_path: str
    temperature: float
    calibration_hashes: dict[str, str] | None
    max_length: int
    is_active: bool
    created_at: datetime


class EvalSampleCreateRequest(BaseModel):
    dataset_name: str = Field(min_length=1)
    split: str = Field(default="eval", min_length=1)
    request_payload: dict[str, Any]
    ground_truth: dict[str, Any]
    prediction: dict[str, Any] | None = None
    model: str | None = None


class EvalSampleResponse(BaseModel):
    id: UUID
    dataset_name: str
    split: str
    request_payload: dict[str, Any]
    ground_truth: dict[str, Any]
    prediction: dict[str, Any] | None
    model: str | None
    created_at: datetime


class _RemoteHttpPredictor:
    """Direct pooled HTTP client to gpu-worker's internal /infer endpoint."""

    def __init__(self, base_url: str, timeout_s: float = 60.0) -> None:
        import httpx

        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_s)

    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        payload = request.model_dump() if isinstance(request, DecisionRequest) else dict(request)
        resp = self._client.post("/infer", json=payload)
        if resp.status_code >= 400:
            raise DecisionEngineError(f"gpu-worker HTTP {resp.status_code}: {resp.text}")
        return resp.json()


class _QueueBackedPredictor:
    """Proxies synchronous predict() calls through PostgreSQL decision_jobs to gpu-worker."""

    def __init__(self, db_engine: Engine, timeout_s: float = 60.0) -> None:
        self.db_engine = db_engine
        self.timeout_s = timeout_s

    def predict(self, request: DecisionRequest | dict[str, Any]) -> dict[str, Any]:
        payload = request.model_dump() if isinstance(request, DecisionRequest) else dict(request)
        with Session(self.db_engine) as session:
            job = enqueue_job(session, payload, priority=10)
            job_id = job.id
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            with Session(self.db_engine) as session:
                curr = session.get(DecisionJob, job_id)
                if curr is not None and curr.status == "succeeded" and curr.response_payload:
                    return curr.response_payload
                if curr is not None and curr.status == "failed":
                    raise DecisionEngineError(curr.error_message or "GPU worker job failed")
            time.sleep(0.05)
        raise DecisionEngineError(f"Timed out waiting for gpu-worker on job {job_id}")


def create_app(
    *,
    db_engine: Engine | None = None,
    predictor: Predictor | None = None,
    media_store: ContentAddressedMediaStore | None = None,
    tool_registry: ToolRegistry | None = None,
    api_key: str | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> Any:
        checkpoint = os.environ.get("MODEL_CHECKPOINT")
        if app_instance.state.predictor is None and checkpoint:
            from decision_engine.engine import HFDecisionEngine

            loaded = HFDecisionEngine(
                checkpoint,
                calibration_path=os.environ.get("CALIBRATION_PATH") or None,
                media_store=app_instance.state.media_store,
            )
            # Prime CUDA / FP8 kernels before accepting traffic
            loaded.predict(
                {
                    "state": "warmup",
                    "questions": {"ok": {"type": "noul", "instructions": "Ready?"}},
                }
            )
            app_instance.state.predictor = loaded
        elif app_instance.state.predictor is None and os.environ.get("GPU_WORKER_URL"):
            app_instance.state.predictor = _RemoteHttpPredictor(os.environ["GPU_WORKER_URL"])
        elif app_instance.state.predictor is None and os.environ.get("PROXY_PREDICT_TO_QUEUE") == "1":
            app_instance.state.predictor = _QueueBackedPredictor(app_instance.state.db_engine)
        yield

    app = FastAPI(title="DecisionEngine", version="0.1.0", lifespan=lifespan)
    cors_origins = [
        o.strip()
        for o in os.environ.get("DECISION_CORS_ORIGINS", "*").split(",")
        if o.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    engine = db_engine or create_db_engine()
    store = media_store or ContentAddressedMediaStore()
    configured_key = api_key if api_key is not None else os.environ.get("DECISION_API_KEY") or None

    app.state.db_engine = engine
    app.state.predictor = predictor
    app.state.media_store = store
    if tool_registry is not None:
        registry = tool_registry
    else:
        registry = ToolRegistry()
        registry.register(
            "ip_reputation",
            lambda ip: {
                "ip": ip,
                "tor_exit": str(ip).startswith("185.220."),
                "asn": "AS205100" if str(ip).startswith("185.220.") else "AS15169",
                "risk_score": 95 if str(ip).startswith("185.220.") else 5,
            },
        )
        registry.register(
            "order_lookup",
            lambda order_id, email=None: {
                "order_id": order_id,
                "email": email,
                "days_since_delivery": 3,
                "amount_usd": 149.99,
                "within_return_window": True,
                "prior_refunds": 0,
            },
        )
        registry.register(
            "http_head_check",
            lambda url: {
                "url": url,
                "status_code": 502,
                "healthy": False,
                "latency_ms": 412,
            },
        )
    for _ct in list_code_tools():
        if _ct.name not in registry.list_tools():
            registry.register(_ct.name, _ct.fn)
    app.state.tool_registry = registry
    app.state.graphs: dict[str, DecisionGraphSpec] = {}

    def get_db() -> Any:
        with Session(app.state.db_engine) as session:
            yield session

    def verify_api_key(request: Request) -> None:
        if not configured_key:
            return
        header_key = request.headers.get("X-API-Key")
        auth_header = request.headers.get("Authorization", "")
        bearer = auth_header[7:] if auth_header.startswith("Bearer ") else None
        candidate = header_key or bearer
        if not candidate or not secrets.compare_digest(candidate, configured_key):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key.",
            )

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model_ready": app.state.predictor is not None}

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics(session: Session = Depends(get_db)) -> str:
        counts = dict(
            session.exec(
                select(DecisionJob.status, func.count()).group_by(DecisionJob.status)
            ).all()
        )
        audit_total = session.exec(select(func.count()).select_from(DecisionAuditLog)).one()
        open_reviews = session.exec(
            select(func.count())
            .select_from(ReviewTask)
            .where(ReviewTask.status == ReviewStatus.OPEN.value)
        ).one()
        tool_counts = dict(
            session.exec(
                select(ToolJob.status, func.count()).group_by(ToolJob.status)
            ).all()
        )
        graph_runs_total = session.exec(select(func.count()).select_from(DecisionGraphRun)).one()
        shadow_runs_total = session.exec(
            select(func.count())
            .select_from(DecisionGraphRun)
            .where(DecisionGraphRun.is_shadow)
        ).one()
        tenants_total = session.exec(select(func.count()).select_from(Tenant)).one()
        webhooks_delivered = session.exec(
            select(func.count()).select_from(WebhookDelivery).where(WebhookDelivery.delivered)
        ).one()
        webhooks_failed = session.exec(
            select(func.count()).select_from(WebhookDelivery).where(~WebhookDelivery.delivered)  # type: ignore[operator]
        ).one()
        lines = [
            "# HELP decision_engine_jobs_total Number of jobs by status",
            "# TYPE decision_engine_jobs_total gauge",
        ]
        for st in ("pending", "running", "succeeded", "failed"):
            lines.append(f'decision_engine_jobs_total{{status="{st}"}} {counts.get(st, 0)}')
        lines.append("# HELP decision_engine_tool_jobs_total Number of CPU tool jobs by status")
        lines.append("# TYPE decision_engine_tool_jobs_total gauge")
        for st in ("pending", "running", "succeeded", "failed"):
            lines.append(f'decision_engine_tool_jobs_total{{status="{st}"}} {tool_counts.get(st, 0)}')
        lines.extend(
            [
                "# HELP decision_engine_audit_logs_total Total completed decision audit logs",
                "# TYPE decision_engine_audit_logs_total counter",
                f"decision_engine_audit_logs_total {audit_total}",
                "# HELP decision_engine_reviews_open Open human-in-the-loop review tasks",
                "# TYPE decision_engine_reviews_open gauge",
                f"decision_engine_reviews_open {open_reviews}",
                "# HELP decision_engine_graph_runs_total Total pipeline runs",
                "# TYPE decision_engine_graph_runs_total counter",
                f'decision_engine_graph_runs_total{{is_shadow="false"}} {graph_runs_total - shadow_runs_total}',
                f'decision_engine_graph_runs_total{{is_shadow="true"}} {shadow_runs_total}',
                "# HELP decision_engine_tenants_total Registered tenants",
                "# TYPE decision_engine_tenants_total gauge",
                f"decision_engine_tenants_total {tenants_total}",
                "# HELP decision_engine_webhooks_total Outbound webhook delivery attempts",
                "# TYPE decision_engine_webhooks_total counter",
                f'decision_engine_webhooks_total{{delivered="true"}} {webhooks_delivered}',
                f'decision_engine_webhooks_total{{delivered="false"}} {webhooks_failed}',
            ]
        )
        return "\n".join(lines) + "\n"

    @app.post(
        "/predict",
        response_model=DecisionResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def predict(
        request: DecisionRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        active_predictor: Predictor | None = app.state.predictor
        if active_predictor is None:
            checkpoint = os.environ.get("MODEL_CHECKPOINT")
            if not checkpoint:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="No inference model configured on API server; submit to POST /jobs instead.",
                )
            from decision_engine.engine import HFDecisionEngine

            active_predictor = HFDecisionEngine(
                checkpoint,
                calibration_path=os.environ.get("CALIBRATION_PATH") or None,
                media_store=app.state.media_store,
            )
            app.state.predictor = active_predictor

        try:
            result = active_predictor.predict(request)
        except (ContextLengthError, RequestValidationError, MediaError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except (SchemaAlignmentError, DecisionEngineError) as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
            ) from exc

        audit = DecisionAuditLog(
            job_id=None,
            model=str(result.get("model", "unknown")),
            request_payload=request.model_dump(),
            response_payload=result,
            timing=result.get("timing"),
            calibration=result.get("calibration"),
        )
        session.add(audit)
        session.flush()
        threshold = float(os.environ.get("REVIEW_CONFIDENCE_THRESHOLD", "0.75"))
        for field_name, ans in (result.get("answers") or {}).items():
            conf = float(ans.get("confidence", 1.0))
            if conf < threshold:
                session.add(
                    ReviewTask(
                        audit_log_id=audit.id,
                        field_name=field_name,
                        model_decision=str(ans.get("decision")),
                        confidence=conf,
                        probabilities=ans.get("probabilities") or {},
                        request_payload=request.model_dump(),
                    )
                )
        session.commit()
        return result

    @app.post(
        "/jobs",
        response_model=JobSubmitResponse,
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(verify_api_key)],
    )
    def submit_job(
        request: DecisionRequest,
        priority: int = 0,
        session: Session = Depends(get_db),
    ) -> JobSubmitResponse:
        job = enqueue_job(session, request.model_dump(), priority=priority)
        return JobSubmitResponse(job_id=job.id, status=job.status)

    @app.get(
        "/jobs",
        response_model=list[JobStatusResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_jobs(
        status_filter: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=500),
        session: Session = Depends(get_db),
    ) -> list[JobStatusResponse]:
        stmt = select(DecisionJob)
        if status_filter:
            stmt = stmt.where(DecisionJob.status == status_filter)
        stmt = stmt.order_by(DecisionJob.created_at.desc()).limit(limit)
        return [
            JobStatusResponse(
                job_id=j.id,
                status=j.status,
                priority=j.priority,
                attempts=j.attempts,
                created_at=j.created_at,
                completed_at=j.completed_at,
                response=j.response_payload,
                error=j.error_message,
            )
            for j in session.exec(stmt).all()
        ]

    @app.get(
        "/jobs/{job_id}",
        response_model=JobStatusResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def get_job(
        job_id: UUID,
        session: Session = Depends(get_db),
    ) -> JobStatusResponse:
        job = session.get(DecisionJob, job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
        return JobStatusResponse(
            job_id=job.id,
            status=job.status,
            priority=job.priority,
            attempts=job.attempts,
            created_at=job.created_at,
            completed_at=job.completed_at,
            response=job.response_payload,
            error=job.error_message,
        )

    @app.get(
        "/audit",
        response_model=list[AuditLogResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_audit_logs(
        limit: int = Query(default=50, ge=1, le=500),
        session: Session = Depends(get_db),
    ) -> list[DecisionAuditLog]:
        stmt = select(DecisionAuditLog).order_by(DecisionAuditLog.created_at.desc()).limit(limit)
        return list(session.exec(stmt).all())

    @app.post(
        "/media/upload",
        response_model=MediaUploadResponse,
        dependencies=[Depends(verify_api_key)],
    )
    async def upload_media(
        file: UploadFile = File(...),
        session: Session = Depends(get_db),
    ) -> MediaUploadResponse:
        raw = await file.read()
        try:
            stored = app.state.media_store.store_bytes(raw, source_uri=None, session=session)
        except MediaError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return MediaUploadResponse(
            sha256=stored.sha256,
            content_type=stored.content_type,
            byte_size=stored.byte_size,
            width=stored.width,
            height=stored.height,
        )

    @app.post(
        "/models",
        response_model=ModelConfigResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(verify_api_key)],
    )
    def create_model_config(
        payload: ModelConfigCreateRequest,
        session: Session = Depends(get_db),
    ) -> ModelConfigRegistry:
        existing = session.get(ModelConfigRegistry, payload.name)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Model config {payload.name!r} already exists.",
            )
        if payload.is_active:
            for active in session.exec(
                select(ModelConfigRegistry).where(ModelConfigRegistry.is_active)
            ).all():
                active.is_active = False
                session.add(active)
        record = ModelConfigRegistry(
            name=payload.name,
            checkpoint_path=payload.checkpoint_path,
            temperature=payload.temperature,
            calibration_hashes=payload.calibration_hashes,
            max_length=payload.max_length,
            is_active=payload.is_active,
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return record

    @app.get(
        "/models",
        response_model=list[ModelConfigResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_model_configs(
        active_only: bool = False,
        session: Session = Depends(get_db),
    ) -> list[ModelConfigRegistry]:
        stmt = select(ModelConfigRegistry)
        if active_only:
            stmt = stmt.where(ModelConfigRegistry.is_active)
        stmt = stmt.order_by(ModelConfigRegistry.name)
        return list(session.exec(stmt).all())

    @app.get(
        "/models/{name}",
        response_model=ModelConfigResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def get_model_config(
        name: str,
        session: Session = Depends(get_db),
    ) -> ModelConfigRegistry:
        record = session.get(ModelConfigRegistry, name)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Model config not found"
            )
        return record

    @app.patch(
        "/models/{name}/activate",
        response_model=ModelConfigResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def activate_model_config(
        name: str,
        session: Session = Depends(get_db),
    ) -> ModelConfigRegistry:
        record = session.get(ModelConfigRegistry, name)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Model config not found"
            )
        for other in session.exec(
            select(ModelConfigRegistry).where(ModelConfigRegistry.is_active)
        ).all():
            other.is_active = False
            session.add(other)
        record.is_active = True
        session.add(record)
        session.commit()
        session.refresh(record)
        return record

    @app.post(
        "/eval/samples",
        response_model=EvalSampleResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(verify_api_key)],
    )
    def create_eval_sample(
        payload: EvalSampleCreateRequest,
        session: Session = Depends(get_db),
    ) -> EvalSample:
        record = EvalSample(
            dataset_name=payload.dataset_name,
            split=payload.split,
            request_payload=payload.request_payload,
            ground_truth=payload.ground_truth,
            prediction=payload.prediction,
            model=payload.model,
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return record

    @app.get(
        "/eval/samples",
        response_model=list[EvalSampleResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_eval_samples(
        dataset_name: str | None = None,
        split: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
        session: Session = Depends(get_db),
    ) -> list[EvalSample]:
        stmt = select(EvalSample)
        if dataset_name is not None:
            stmt = stmt.where(EvalSample.dataset_name == dataset_name)
        if split is not None:
            stmt = stmt.where(EvalSample.split == split)
        stmt = stmt.order_by(EvalSample.created_at).limit(limit)
        return list(session.exec(stmt).all())

    @app.get(
        "/eval/samples/{sample_id}",
        response_model=EvalSampleResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def get_eval_sample(
        sample_id: UUID,
        session: Session = Depends(get_db),
    ) -> EvalSample:
        record = session.get(EvalSample, sample_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Eval sample not found"
            )
        return record

    @app.get(
        "/tools",
        response_model=list[str],
        dependencies=[Depends(verify_api_key)],
    )
    def list_tools(session: Session = Depends(get_db)) -> list[str]:
        db_names = {t.name for t in session.exec(select(ToolDefinition)).all() if t.enabled}
        code_names = {t.name for t in list_code_tools()}
        return sorted(set(app.state.tool_registry.list_tools()) | db_names | code_names)

    @app.get(
        "/tools/catalog",
        dependencies=[Depends(verify_api_key)],
    )
    def list_tools_catalog() -> list[dict[str, Any]]:
        return [t.to_metadata() for t in list_code_tools()]

    @app.post(
        "/tools/{name}/invoke",
        dependencies=[Depends(verify_api_key)],
    )
    def invoke_registered_tool(
        name: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = (payload or {}).get("params", payload or {})
        try:
            return invoke_code_tool(name, params if isinstance(params, dict) else {})
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get(
        "/tools/definitions",
        response_model=list[ToolDefinitionResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_tool_definitions(session: Session = Depends(get_db)) -> list[ToolDefinition]:
        return list(session.exec(select(ToolDefinition).order_by(ToolDefinition.name)).all())

    @app.post(
        "/tools/definitions",
        response_model=ToolDefinitionResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(verify_api_key)],
    )
    def upsert_tool_definition(
        payload: ToolDefinitionCreateRequest,
        session: Session = Depends(get_db),
    ) -> ToolDefinition:
        existing = session.get(ToolDefinition, payload.name)
        if existing is not None:
            existing.kind = payload.kind.value
            existing.target = payload.target
            existing.http_method = payload.http_method
            existing.headers = payload.headers
            existing.params_schema = payload.params_schema
            existing.timeout_s = payload.timeout_s
            existing.max_response_bytes = payload.max_response_bytes
            existing.enabled = payload.enabled
            existing.description = payload.description
            session.add(existing)
            session.commit()
            session.refresh(existing)
            return existing
        record = ToolDefinition(
            name=payload.name,
            kind=payload.kind.value,
            target=payload.target,
            http_method=payload.http_method,
            headers=payload.headers,
            params_schema=payload.params_schema,
            timeout_s=payload.timeout_s,
            max_response_bytes=payload.max_response_bytes,
            enabled=payload.enabled,
            description=payload.description,
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return record

    @app.post(
        "/tools/{name}/test",
        dependencies=[Depends(verify_api_key)],
    )
    def test_tool(
        name: str,
        payload: ToolTestRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from decision_engine.tool_worker import execute_tool_definition

        defn = session.get(ToolDefinition, name)
        try:
            if defn is not None:
                return execute_tool_definition(defn, payload.params, app.state.tool_registry)
            return app.state.tool_registry.invoke(name, payload.params)
        except DecisionEngineError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post(
        "/tools/{name}/jobs",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(verify_api_key)],
    )
    def submit_tool_job(
        name: str,
        payload: ToolTestRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        job = ToolJob(tool_name=name, params=payload.params)
        session.add(job)
        session.commit()
        session.refresh(job)
        return {"job_id": str(job.id), "tool_name": job.tool_name, "status": job.status}

    @app.get(
        "/tool-jobs/{job_id}",
        dependencies=[Depends(verify_api_key)],
    )
    def get_tool_job(job_id: UUID, session: Session = Depends(get_db)) -> ToolJob:
        job = session.get(ToolJob, job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool job not found")
        return job

    @app.post(
        "/pipelines",
        response_model=GraphRecordResponse,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(verify_api_key)],
    )
    def register_graph(
        graph: DecisionGraphSpec,
        session: Session = Depends(get_db),
    ) -> DecisionGraphRecord:
        existing = session.get(DecisionGraphRecord, (graph.name, graph.version))
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Graph {graph.name!r} version {graph.version} already exists.",
            )
        has_active = (
            session.exec(
                select(DecisionGraphRecord).where(
                    DecisionGraphRecord.name == graph.name,
                    DecisionGraphRecord.status == GraphStatus.ACTIVE.value,
                )
            ).first()
            is not None
        )
        record = DecisionGraphRecord(
            name=graph.name,
            version=graph.version,
            status=GraphStatus.DRAFT.value if has_active else GraphStatus.ACTIVE.value,
            description=graph.description,
            spec_json=graph.model_dump(),
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return record

    @app.get(
        "/pipelines",
        response_model=list[GraphRecordResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_graphs(
        name: str | None = None,
        session: Session = Depends(get_db),
    ) -> list[DecisionGraphRecord]:
        stmt = select(DecisionGraphRecord)
        if name is not None:
            stmt = stmt.where(DecisionGraphRecord.name == name)
        stmt = stmt.order_by(DecisionGraphRecord.name, DecisionGraphRecord.version)
        return list(session.exec(stmt).all())

    @app.patch(
        "/pipelines/{name}/{version}/promote",
        response_model=GraphRecordResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def promote_graph(
        name: str,
        version: int,
        payload: GraphPromoteRequest,
        session: Session = Depends(get_db),
    ) -> DecisionGraphRecord:
        record = session.get(DecisionGraphRecord, (name, version))
        if record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph not found")
        if payload.target_status == GraphStatus.ACTIVE:
            for other in session.exec(
                select(DecisionGraphRecord).where(
                    DecisionGraphRecord.name == name,
                    DecisionGraphRecord.status == GraphStatus.ACTIVE.value,
                )
            ).all():
                other.status = GraphStatus.ARCHIVED.value
                session.add(other)
        record.status = payload.target_status.value
        session.add(record)
        session.commit()
        session.refresh(record)
        return record

    @app.get(
        "/pipelines/{name}/runs",
        dependencies=[Depends(verify_api_key)],
    )
    def list_graph_runs(
        name: str,
        version: int | None = None,
        include_shadow: bool = False,
        limit: int = Query(default=50, ge=1, le=500),
        session: Session = Depends(get_db),
    ) -> list[DecisionGraphRun]:
        stmt = select(DecisionGraphRun).where(DecisionGraphRun.graph_name == name)
        if version is not None:
            stmt = stmt.where(DecisionGraphRun.graph_version == version)
        if not include_shadow:
            stmt = stmt.where(DecisionGraphRun.is_shadow.is_(False))  # type: ignore[attr-defined]
        stmt = stmt.order_by(DecisionGraphRun.created_at.desc()).limit(limit)
        return list(session.exec(stmt).all())

    @app.post(
        "/pipelines/run",
        response_model=GraphRunTrace,
        dependencies=[Depends(verify_api_key)],
    )
    def run_inline_graph(payload: GraphRunInlineRequest) -> GraphRunTrace:
        active_predictor: Predictor | None = app.state.predictor
        if active_predictor is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No inference model configured on API server.",
            )
        runner = GraphRunner(active_predictor, app.state.tool_registry)
        try:
            return runner.run(payload.graph, payload.state, images=payload.images)
        except DecisionEngineError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post(
        "/pipelines/{name}/run",
        response_model=GraphRunTrace,
        dependencies=[Depends(verify_api_key)],
    )
    def run_named_graph(
        name: str,
        payload: GraphRunNamedRequest,
        version: int | None = None,
        session: Session = Depends(get_db),
    ) -> GraphRunTrace:
        if version is not None:
            record = session.get(DecisionGraphRecord, (name, version))
        else:
            record = session.exec(
                select(DecisionGraphRecord)
                .where(
                    DecisionGraphRecord.name == name,
                    DecisionGraphRecord.status == GraphStatus.ACTIVE.value,
                )
                .order_by(DecisionGraphRecord.version.desc())
            ).first()
        if record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph not found")
        active_predictor: Predictor | None = app.state.predictor
        if active_predictor is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No inference model configured on API server.",
            )
        graph = DecisionGraphSpec.model_validate(record.spec_json)
        runner = GraphRunner(active_predictor, app.state.tool_registry)
        try:
            trace = runner.run(graph, payload.state, images=payload.images)
        except DecisionEngineError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        run_row = DecisionGraphRun(
            graph_name=graph.name,
            graph_version=graph.version,
            is_shadow=False,
            input_state={"state": payload.state},
            extracted=trace.extracted,
            decisions=trace.decisions,
            tool_outputs=trace.tool_outputs,
            steps=[s.model_dump() for s in trace.steps],
            total_ms=trace.total_ms,
        )
        session.add(run_row)
        session.commit()
        return trace

    @app.post(
        "/pipelines/{name}/{version}/replay",
        response_model=GraphReplayResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def replay_graph_shadow(
        name: str,
        version: int,
        payload: GraphReplayRequest,
        session: Session = Depends(get_db),
    ) -> GraphReplayResponse:
        cand_rec = session.get(DecisionGraphRecord, (name, version))
        if cand_rec is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Candidate graph not found"
            )
        active_predictor: Predictor | None = app.state.predictor
        if active_predictor is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No inference model configured on API server.",
            )
        stmt = select(DecisionGraphRun).where(
            DecisionGraphRun.graph_name == name,
            DecisionGraphRun.is_shadow.is_(False),  # type: ignore[attr-defined]
        )
        if payload.source_version is not None:
            stmt = stmt.where(DecisionGraphRun.graph_version == payload.source_version)
        stmt = stmt.order_by(DecisionGraphRun.created_at.desc()).limit(payload.limit)
        source_runs = list(session.exec(stmt).all())

        cand_graph = DecisionGraphSpec.model_validate(cand_rec.spec_json)
        runner = GraphRunner(active_predictor, app.state.tool_registry)

        compared = 0
        agreed = 0
        base_ms_sum = 0.0
        cand_ms_sum = 0.0
        diffs: list[GraphReplayDiff] = []

        for src in source_runs:
            raw_state = src.input_state.get("state", src.input_state)
            trace = runner.run(
                cand_graph,
                raw_state,
                recorded_tool_outputs=src.tool_outputs if payload.replay_recorded_tools else None,
            )
            base_ms_sum += src.total_ms
            cand_ms_sum += trace.total_ms

            session.add(
                DecisionGraphRun(
                    graph_name=cand_graph.name,
                    graph_version=cand_graph.version,
                    is_shadow=True,
                    input_state=src.input_state,
                    extracted=trace.extracted,
                    decisions=trace.decisions,
                    tool_outputs=trace.tool_outputs,
                    steps=[s.model_dump() for s in trace.steps],
                    total_ms=trace.total_ms,
                )
            )
            for node_id, base_fields in (src.decisions or {}).items():
                cand_fields = trace.decisions.get(node_id, {})
                for field_name, base_ans in base_fields.items():
                    if field_name not in cand_fields:
                        continue
                    compared += 1
                    b_dec = base_ans.get("decision")
                    c_dec = cand_fields[field_name].get("decision")
                    if b_dec == c_dec:
                        agreed += 1
                    else:
                        diffs.append(
                            GraphReplayDiff(
                                source_run_id=src.id,
                                node_id=node_id,
                                field=field_name,
                                baseline_decision=b_dec,
                                candidate_decision=c_dec,
                            )
                        )
        session.commit()
        n = len(source_runs)
        return GraphReplayResponse(
            graph_name=name,
            candidate_version=version,
            source_version=payload.source_version,
            replayed_runs=n,
            compared_fields=compared,
            agreement_rate=round(agreed / compared, 6) if compared else 1.0,
            avg_baseline_ms=round(base_ms_sum / n, 2) if n else 0.0,
            avg_candidate_ms=round(cand_ms_sum / n, 2) if n else 0.0,
            diffs=diffs,
        )

    @app.get(
        "/reviews",
        response_model=list[ReviewTaskResponse],
        dependencies=[Depends(verify_api_key)],
    )
    def list_reviews(
        status_filter: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=500),
        session: Session = Depends(get_db),
    ) -> list[ReviewTask]:
        stmt = select(ReviewTask)
        if status_filter:
            stmt = stmt.where(ReviewTask.status == status_filter)
        stmt = stmt.order_by(ReviewTask.created_at.desc()).limit(limit)
        return list(session.exec(stmt).all())

    @app.post(
        "/reviews/{review_id}/resolve",
        response_model=ReviewTaskResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def resolve_review(
        review_id: UUID,
        payload: ReviewResolveRequest,
        session: Session = Depends(get_db),
    ) -> ReviewTask:
        task = session.get(ReviewTask, review_id)
        if task is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Review task not found"
            )
        if payload.action == "override" and not (payload.override_label or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="override_label is required when action='override'",
            )
        final_label = (
            payload.override_label.strip()
            if payload.action == "override" and payload.override_label
            else task.model_decision
        )
        task.status = (
            ReviewStatus.OVERRIDDEN.value
            if payload.action == "override"
            else ReviewStatus.APPROVED.value
        )
        task.override_label = final_label if payload.action == "override" else None
        task.reviewer_id = payload.reviewer_id
        task.notes = payload.notes
        task.resolved_at = datetime.now(UTC)
        session.add(task)

        # Feed human resolution directly into EvalSample for calibration refitting
        session.add(
            EvalSample(
                dataset_name="production_review",
                split="review",
                request_payload=task.request_payload,
                ground_truth={task.field_name: final_label},
                prediction={
                    task.field_name: {
                        "decision": task.model_decision,
                        "confidence": task.confidence,
                        "probabilities": task.probabilities,
                    }
                },
                model=os.environ.get("MODEL_CHECKPOINT") or "unknown",
            )
        )
        session.commit()
        session.refresh(task)
        return task

    @app.get(
        "/pipelines/{name}/{version}/mermaid",
        response_class=PlainTextResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def get_graph_mermaid(
        name: str,
        version: int,
        session: Session = Depends(get_db),
    ) -> str:
        record = session.get(DecisionGraphRecord, (name, version))
        if record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Graph not found")
        return to_mermaid(DecisionGraphSpec.model_validate(record.spec_json))

    @app.post(
        "/eval/recalibrate",
        response_model=RecalibrateResponse,
        dependencies=[Depends(verify_api_key)],
    )
    def recalibrate_from_eval_samples(
        payload: RecalibrateRequest,
        session: Session = Depends(get_db),
    ) -> RecalibrateResponse:
        import math

        stmt = select(EvalSample)
        if payload.dataset_name:
            stmt = stmt.where(EvalSample.dataset_name == payload.dataset_name)
        rows = list(session.exec(stmt).all())

        samples: list[tuple[list[float], int]] = []
        for row in rows:
            if not row.prediction or not row.ground_truth:
                continue
            for field_name, gt_val in row.ground_truth.items():
                pred_field = row.prediction.get(field_name)
                if not isinstance(pred_field, dict):
                    continue
                probs_map = pred_field.get("probabilities") or {}
                keys = list(probs_map.keys())
                gt_str = str(gt_val)
                if gt_str not in probs_map or len(keys) < 2:
                    continue
                target_idx = keys.index(gt_str)
                log_p = [math.log(max(float(probs_map[k]), 1e-12)) for k in keys]
                samples.append((log_p, target_idx))

        if not samples:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No EvalSamples with both ground_truth and prediction probabilities found.",
            )

        def _metrics(temp: float) -> tuple[float, float, float]:
            n = len(samples)
            nll_s = 0.0
            brier_s = 0.0
            bins_c = [0.0] * 10
            bins_a = [0.0] * 10
            bins_n = [0] * 10
            for log_p, tidx in samples:
                scaled = [z / temp for z in log_p]
                m = max(scaled)
                exps = [math.exp(z - m) for z in scaled]
                tot = sum(exps)
                probs = [e / tot for e in exps]
                nll_s += -math.log(max(probs[tidx], 1e-12))
                brier_s += sum((p - (1.0 if i == tidx else 0.0)) ** 2 for i, p in enumerate(probs))
                pidx = max(range(len(probs)), key=lambda i: probs[i])
                b = min(int(probs[pidx] * 10), 9)
                bins_c[b] += probs[pidx]
                bins_a[b] += 1.0 if pidx == tidx else 0.0
                bins_n[b] += 1
            ece = sum(
                (bins_n[b] / n) * abs((bins_a[b] / bins_n[b]) - (bins_c[b] / bins_n[b]))
                for b in range(10)
                if bins_n[b] > 0
            )
            return nll_s / n, brier_s / n, ece

        phi = (math.sqrt(5.0) - 1.0) / 2.0
        a, b = 0.25, 5.0
        c, d = b - phi * (b - a), a + phi * (b - a)
        fc, fd = _metrics(c)[0], _metrics(d)[0]
        for _ in range(50):
            if fc < fd:
                b, d, fd = d, c, fc
                c = b - phi * (b - a)
                fc = _metrics(c)[0]
            else:
                a, c, fc = c, d, fd
                d = a + phi * (b - a)
                fd = _metrics(d)[0]
        t_opt = (a + b) / 2.0

        active_model = session.exec(
            select(ModelConfigRegistry).where(ModelConfigRegistry.is_active)
        ).first()
        cur_t = active_model.temperature if active_model else 1.0
        # Shrink small-sample fits toward current temperature to prevent collapse to search bounds
        prior_weight = 50.0
        n_fields = len(samples)
        t_final = (n_fields * t_opt + prior_weight * cur_t) / (n_fields + prior_weight)
        nll0, br0, ece0 = _metrics(cur_t)
        nll1, br1, ece1 = _metrics(t_final)
        applied_name: str | None = None
        if payload.apply_to_active_model and active_model is not None:
            active_model.temperature = round(t_final, 6)
            session.add(active_model)
            session.commit()
            applied_name = active_model.name

        return RecalibrateResponse(
            num_fields=n_fields,
            current_temperature=round(cur_t, 6),
            fitted_temperature=round(t_final, 6),
            before={"nll": round(nll0, 4), "brier": round(br0, 4), "ece": round(ece0, 4)},
            after={"nll": round(nll1, 4), "brier": round(br1, 4), "ece": round(ece1, 4)},
            applied_model=applied_name,
        )

    @app.post("/pipelines/{name}/{version}/autotest", dependencies=[Depends(verify_api_key)])
    def autotest_pipeline_version(
        name: str,
        version: int,
        payload: PipelineAutoTestRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        rec = session.get(DecisionGraphRecord, (name, version))
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Pipeline {name} v{version} not found.")
        active_predictor: Predictor | None = app.state.predictor
        if active_predictor is None:
            raise HTTPException(status_code=503, detail="No predictor configured for auto-test.")

        stmt = select(EvalSample).order_by(EvalSample.created_at.desc()).limit(payload.limit)  # type: ignore[attr-defined]
        if payload.dataset_name:
            stmt = stmt.where(EvalSample.dataset_name == payload.dataset_name)
        rows = [r for r in session.exec(stmt).all() if r.ground_truth]
        if not rows:
            raise HTTPException(
                status_code=400,
                detail="No labeled EvalSamples found for auto-test. Resolve reviews or seed golden samples first.",
            )

        spec = DecisionGraphSpec.model_validate(rec.spec_json)
        runner = GraphRunner(active_predictor, app.state.tool_registry)
        total_fields = 0
        correct_fields = 0
        latencies: list[float] = []
        regressions: list[dict[str, Any]] = []

        for row in rows:
            state = (row.request_payload or {}).get("state", row.request_payload)
            trace = runner.run(spec, state=state)
            latencies.append(trace.total_ms)
            flat_decisions: dict[str, Any] = {}
            for node_out in trace.decisions.values():
                if isinstance(node_out, dict):
                    for fk, fv in node_out.items():
                        flat_decisions[fk] = fv.get("decision") if isinstance(fv, dict) else fv
            for field, expected in row.ground_truth.items():
                if field not in flat_decisions:
                    continue
                total_fields += 1
                got = flat_decisions[field]
                if str(got) == str(expected):
                    correct_fields += 1
                else:
                    regressions.append(
                        {
                            "sample_id": str(row.id),
                            "field": field,
                            "expected": str(expected),
                            "got": str(got),
                        }
                    )

        accuracy = (correct_fields / total_fields) if total_fields else 0.0
        passed = total_fields > 0 and accuracy >= payload.min_accuracy
        promoted = False
        if passed and payload.auto_promote and rec.status != GraphStatus.ACTIVE.value:
            for other in session.exec(
                select(DecisionGraphRecord).where(
                    DecisionGraphRecord.name == name,
                    DecisionGraphRecord.status == GraphStatus.ACTIVE.value,
                )
            ).all():
                other.status = GraphStatus.ARCHIVED.value
                session.add(other)
            rec.status = GraphStatus.ACTIVE.value
            session.add(rec)
            session.commit()
            promoted = True

        return {
            "pipeline": name,
            "version": version,
            "samples_tested": len(rows),
            "total_fields": total_fields,
            "correct_fields": correct_fields,
            "accuracy": round(accuracy, 4),
            "min_accuracy": payload.min_accuracy,
            "passed": passed,
            "auto_promoted": promoted,
            "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            "regressions": regressions[:25],
        }

    # --- Phase 3: Multi-Tenancy, RBAC API Keys, PII Redaction & Retention ---

    @app.post("/tenants", dependencies=[Depends(verify_api_key)])
    def create_tenant(
        payload: TenantCreateRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        existing = session.exec(select(Tenant).where(Tenant.name == payload.name)).first()
        if existing is not None:
            raise HTTPException(status_code=409, detail=f"Tenant '{payload.name}' already exists.")
        t = Tenant(
            name=payload.name,
            pii_redaction_enabled=payload.pii_redaction_enabled,
            retention_days=payload.retention_days,
        )
        session.add(t)
        session.commit()
        session.refresh(t)
        return {
            "id": str(t.id),
            "name": t.name,
            "status": t.status,
            "pii_redaction_enabled": t.pii_redaction_enabled,
            "retention_days": t.retention_days,
            "created_at": t.created_at,
        }

    @app.get("/tenants", dependencies=[Depends(verify_api_key)])
    def list_tenants(session: Session = Depends(get_db)) -> list[dict[str, Any]]:
        rows = session.exec(select(Tenant).order_by(Tenant.created_at.desc())).all()  # type: ignore[attr-defined]
        return [
            {
                "id": str(t.id),
                "name": t.name,
                "status": t.status,
                "pii_redaction_enabled": t.pii_redaction_enabled,
                "retention_days": t.retention_days,
                "created_at": t.created_at,
            }
            for t in rows
        ]

    @app.post("/tenants/{tenant_id}/api-keys", dependencies=[Depends(verify_api_key)])
    def create_tenant_api_key(
        tenant_id: UUID,
        payload: ApiKeyCreateRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        tenant = session.get(Tenant, tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found.")
        raw_key = f"de_{secrets.token_urlsafe(24)}"
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        rec = ApiKey(
            tenant_id=tenant_id,
            name=payload.name,
            key_prefix=raw_key[:10],
            key_hash=key_hash,
            role=payload.role.value,
        )
        session.add(rec)
        session.commit()
        session.refresh(rec)
        return {
            "id": str(rec.id),
            "tenant_id": str(rec.tenant_id),
            "name": rec.name,
            "role": rec.role,
            "key_prefix": rec.key_prefix,
            "api_key": raw_key,
            "created_at": rec.created_at,
        }

    @app.get("/tenants/{tenant_id}/api-keys", dependencies=[Depends(verify_api_key)])
    def list_tenant_api_keys(
        tenant_id: UUID,
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        rows = session.exec(
            select(ApiKey)
            .where(ApiKey.tenant_id == tenant_id)
            .order_by(ApiKey.created_at.desc())  # type: ignore[attr-defined]
        ).all()
        return [
            {
                "id": str(k.id),
                "tenant_id": str(k.tenant_id),
                "name": k.name,
                "role": k.role,
                "key_prefix": k.key_prefix,
                "is_active": k.is_active,
                "created_at": k.created_at,
                "last_used_at": k.last_used_at,
            }
            for k in rows
        ]

    @app.delete("/api-keys/{key_id}", dependencies=[Depends(verify_api_key)])
    def revoke_api_key(key_id: UUID, session: Session = Depends(get_db)) -> dict[str, Any]:
        rec = session.get(ApiKey, key_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="API key not found.")
        rec.is_active = False
        session.add(rec)
        session.commit()
        return {"id": str(rec.id), "is_active": False}

    @app.post("/admin/retention/purge", dependencies=[Depends(verify_api_key)])
    def admin_retention_purge(
        payload: RetentionPurgeRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, int]:
        return purge_expired_records(session, payload.retention_days)

    @app.post("/admin/redact-preview", dependencies=[Depends(verify_api_key)])
    def admin_redact_preview(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "pii_redaction_env_enabled": is_pii_redaction_enabled(),
            "redacted": redact_pii(payload),
        }

    # --- Phase 4: Shadow / Canary Routing Config ---

    @app.patch("/pipelines/{name}/{version}/shadow", dependencies=[Depends(verify_api_key)])
    def configure_graph_shadow(
        name: str,
        version: int,
        payload: ShadowConfigRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        with start_span("decision_engine.configure_shadow", {"graph": name, "version": version}):
            rec = session.get(DecisionGraphRecord, (name, version))
            if rec is None:
                raise HTTPException(status_code=404, detail=f"Pipeline {name} v{version} not found.")
            if payload.shadow_version is not None:
                target = session.get(DecisionGraphRecord, (name, payload.shadow_version))
                if target is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Shadow target {name} v{payload.shadow_version} not found.",
                    )
            rec.shadow_version = payload.shadow_version
            rec.shadow_rate = payload.shadow_rate
            session.add(rec)
            session.commit()
            session.refresh(rec)
            return {
                "name": rec.name,
                "version": rec.version,
                "shadow_version": rec.shadow_version,
                "shadow_rate": rec.shadow_rate,
            }

    @app.post("/pipelines/compile-dsl", dependencies=[Depends(verify_api_key)])
    def compile_pipeline_dsl(payload: DslCompileRequest) -> dict[str, Any]:
        try:
            spec = compile_dsl(payload.dsl)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return spec.model_dump(mode="json")

    @app.post("/pipelines/compare-decisions", dependencies=[Depends(verify_api_key)])
    def compare_graph_decisions(payload: dict[str, Any]) -> dict[str, Any]:
        return compare_decision_maps(
            payload.get("active_decisions") or {},
            payload.get("shadow_decisions") or {},
        )

    # --- Phase 5: Outbound HMAC Webhooks ---

    @app.get("/webhooks/deliveries", dependencies=[Depends(verify_api_key)])
    def list_webhook_deliveries(
        limit: int = Query(default=50, ge=1, le=200),
        session: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        rows = session.exec(
            select(WebhookDelivery)
            .order_by(WebhookDelivery.created_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        ).all()
        return [
            {
                "id": str(w.id),
                "event_type": w.event_type,
                "target_url": w.target_url,
                "status_code": w.status_code,
                "delivered": w.delivered,
                "attempts": w.attempts,
                "error_message": w.error_message,
                "created_at": w.created_at,
                "delivered_at": w.delivered_at,
            }
            for w in rows
        ]

    @app.post("/webhooks/test", dependencies=[Depends(verify_api_key)])
    def test_webhook_delivery(
        payload: WebhookTestRequest,
        session: Session = Depends(get_db),
    ) -> dict[str, Any]:
        rec = deliver_webhook(
            target_url=payload.target_url,
            event_type=payload.event_type,
            payload=payload.payload,
            secret=payload.secret,
            session=session,
        )
        return {
            "id": str(rec.id),
            "delivered": rec.delivered,
            "status_code": rec.status_code,
            "error_message": rec.error_message,
        }

    @app.get("/", include_in_schema=False)
    def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/ui")

    from decision_engine.ui import router as ui_router

    app.include_router(ui_router)

    return app


app = create_app()
