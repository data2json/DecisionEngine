"""Typed Python HTTP SDK for DecisionEngine."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class DecisionEngineClient:
    """Lightweight, zero-extra-dependency Python client for DecisionEngine REST API."""

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else None

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def predict(
        self,
        *,
        state: str | dict[str, Any],
        questions: dict[str, Any],
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"state": state, "questions": questions}
        if images:
            payload["images"] = images
        return self._request("POST", "/predict", payload)

    def submit_job(
        self,
        *,
        state: str | dict[str, Any],
        questions: dict[str, Any],
        priority: int = 0,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/jobs?priority={priority}",
            {"state": state, "questions": questions},
        )

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/jobs/{job_id}")

    def list_pipelines(self) -> list[dict[str, Any]]:
        return self._request("GET", "/pipelines")

    def run_pipeline(
        self,
        name: str,
        *,
        state: str | dict[str, Any],
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"state": state}
        if images:
            payload["images"] = images
        return self._request("POST", f"/pipelines/{name}/run", payload)

    def shadow_replay(
        self,
        name: str,
        version: int,
        *,
        limit: int = 50,
        replay_recorded_tools: bool = True,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/pipelines/{name}/{version}/replay",
            {"limit": limit, "replay_recorded_tools": replay_recorded_tools},
        )

    def recalibrate(
        self,
        *,
        dataset_name: str | None = None,
        apply_to_active_model: bool = False,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/eval/recalibrate",
            {
                "dataset_name": dataset_name,
                "apply_to_active_model": apply_to_active_model,
            },
        )

    def create_tenant(
        self,
        name: str,
        *,
        pii_redaction_enabled: bool = False,
        retention_days: int | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/tenants",
            {
                "name": name,
                "pii_redaction_enabled": pii_redaction_enabled,
                "retention_days": retention_days,
            },
        )
