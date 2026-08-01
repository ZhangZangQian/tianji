"""Bounded Prometheus query adapter."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

import httpx

from tianji_ops_agent.adapters._safe_results import bound_strings
from tianji_ops_agent.domain.models import ToolResult
from tianji_ops_agent.evidence.store import EvidenceStore


class PrometheusAdapter:
    """Translate Prometheus range queries into redacted, bounded ToolResults."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        auth_headers: Mapping[str, str],
        timeout: float,
        evidence_store: EvidenceStore,
        max_series: int = 100,
        max_value_bytes: int = 4_096,
    ) -> None:
        if max_series <= 0:
            raise ValueError("maximum Prometheus series must be positive")
        if max_value_bytes <= 0:
            raise ValueError("maximum Prometheus value size must be positive")
        if timeout <= 0:
            raise ValueError("Prometheus timeout must be positive")
        if not base_url.strip():
            raise ValueError("Prometheus base URL must not be blank")
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._auth_headers = dict(auth_headers)
        self._timeout = timeout
        self._evidence_store = evidence_store
        self._max_series = max_series
        self._max_value_bytes = max_value_bytes

    async def query(self, *, expression: str, start: str, end: str) -> ToolResult:
        """Execute one range query while keeping credentials and raw data out of results."""
        try:
            response = await self._client.get(
                f"{self._base_url}/api/v1/query_range",
                params={"query": expression, "start": start, "end": end},
                headers=self._auth_headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            return ToolResult.failed(
                error_code="prometheus_request_failed",
                retryable=True,
                summary="Prometheus query failed.",
            )
        try:
            payload = response.json()
            series = _prometheus_series(payload)
        except (TypeError, ValueError):
            return ToolResult.failed(
                error_code="prometheus_invalid_response",
                retryable=False,
                summary="Prometheus returned an invalid response.",
            )

        bounded_series = series[: self._max_series]
        safe_value = self._evidence_store.redact_for_agent(bounded_series)
        safe_value, value_truncated = bound_strings(
            safe_value,
            max_bytes=self._max_value_bytes,
        )
        if not isinstance(safe_value, list):
            raise TypeError("redacted Prometheus series must remain a list")
        evidence_ref = self._evidence_store.put(
            source="prometheus",
            content=response.content,
            locator=f"{self._base_url}/api/v1/query_range",
            query={"expression": expression, "start": start, "end": end},
        )
        evidence_truncated = self._evidence_store.read_redacted(evidence_ref).truncated
        truncated = len(series) > self._max_series or value_truncated or evidence_truncated
        return ToolResult.succeeded(
            summary=f"Prometheus returned {len(safe_value)} bounded series.",
            data={"series": safe_value},
            evidence_refs=(evidence_ref,),
            warnings=("truncated",) if truncated else (),
        )


def _prometheus_series(payload: object) -> list[object]:
    if not isinstance(payload, Mapping) or payload.get("status") != "success":
        raise ValueError("Prometheus response was not successful")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise TypeError("Prometheus response data was missing")
    result = data.get("result")
    if not isinstance(result, list):
        raise TypeError("Prometheus response series were missing")
    return cast(list[object], result)
