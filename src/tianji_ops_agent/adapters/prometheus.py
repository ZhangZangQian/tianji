"""Bounded Prometheus query adapter."""

from __future__ import annotations

import math
from collections.abc import Mapping

import httpx

from tianji_ops_agent.adapters._http import http_failure
from tianji_ops_agent.adapters._safe_results import (
    MIN_TOOL_RESULT_BYTES,
    bound_strings,
    result_too_large_failure,
    tool_result_json_size,
)
from tianji_ops_agent.domain.models import EvidenceRef, ToolResult
from tianji_ops_agent.evidence.store import (
    EvidenceStoreLike,
    put_evidence,
    read_redacted_evidence,
)


class PrometheusAdapter:
    """Translate Prometheus range queries into redacted, bounded ToolResults."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        auth_headers: Mapping[str, str],
        timeout: float,
        evidence_store: EvidenceStoreLike,
        max_series: int = 100,
        max_samples: int = 1_000,
        max_labels: int = 1_000,
        max_value_bytes: int = 4_096,
        max_result_bytes: int = 65_536,
    ) -> None:
        if max_series <= 0:
            raise ValueError("maximum Prometheus series must be positive")
        if max_value_bytes <= 0:
            raise ValueError("maximum Prometheus value size must be positive")
        if max_samples <= 0:
            raise ValueError("maximum Prometheus samples must be positive")
        if max_labels <= 0:
            raise ValueError("maximum Prometheus labels must be positive")
        if max_result_bytes < MIN_TOOL_RESULT_BYTES:
            raise ValueError("maximum Prometheus result size is too small")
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
        self._max_samples = max_samples
        self._max_labels = max_labels
        self._max_value_bytes = max_value_bytes
        self._max_result_bytes = max_result_bytes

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
        except httpx.HTTPError as exc:
            return http_failure(
                service="Prometheus",
                error_code="prometheus_request_failed",
                error=exc,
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

        bounded_series, semantic_truncated = _bound_prometheus_series(
            series,
            max_series=self._max_series,
            max_samples=self._max_samples,
            max_labels=self._max_labels,
        )
        safe_value = self._evidence_store.redact_for_agent(bounded_series)
        safe_value, value_truncated = bound_strings(
            safe_value,
            max_bytes=self._max_value_bytes,
        )
        if not isinstance(safe_value, list):
            raise TypeError("redacted Prometheus series must remain a list")
        evidence_ref = await put_evidence(
            self._evidence_store,
            source="prometheus",
            content=response.content,
            locator=f"{self._base_url}/api/v1/query_range",
            query={"expression": expression, "start": start, "end": end},
        )
        evidence_truncated = (
            await read_redacted_evidence(self._evidence_store, evidence_ref)
        ).truncated
        return _bounded_prometheus_result(
            safe_value,
            evidence_ref=evidence_ref,
            already_truncated=semantic_truncated or value_truncated or evidence_truncated,
            max_bytes=self._max_result_bytes,
        )


def _prometheus_series(payload: object) -> list[dict[str, object]]:
    if not isinstance(payload, Mapping) or payload.get("status") != "success":
        raise ValueError("Prometheus response was not successful")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise TypeError("Prometheus response data was missing")
    if data.get("resultType") != "matrix":
        raise ValueError("Prometheus range response type was invalid")
    result = data.get("result")
    if not isinstance(result, list):
        raise TypeError("Prometheus response series were missing")
    normalized: list[dict[str, object]] = []
    for member in result:
        if not isinstance(member, Mapping):
            raise TypeError("Prometheus series member was invalid")
        metric = _string_mapping(member.get("metric"), "Prometheus metric labels")
        samples = member.get("values")
        if not isinstance(samples, list):
            raise TypeError("Prometheus samples were invalid")
        normalized_samples = [_prometheus_sample(sample) for sample in samples]
        normalized.append({"metric": metric, "values": normalized_samples})
    return normalized


def _prometheus_sample(value: object) -> list[object]:
    if not isinstance(value, list | tuple) or len(value) != 2:
        raise TypeError("Prometheus sample was invalid")
    timestamp, sample_value = value
    if not _is_scalar(timestamp) or not _is_scalar(sample_value):
        raise TypeError("Prometheus sample values were invalid")
    return [timestamp, sample_value]


def _is_scalar(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, str | int)


def _string_mapping(value: object, label: str) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{label} were invalid")
    normalized: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise TypeError(f"{label} were invalid")
        normalized[key] = item
    return normalized


def _bound_prometheus_series(
    series: list[dict[str, object]],
    *,
    max_series: int,
    max_samples: int,
    max_labels: int,
) -> tuple[list[object], bool]:
    bounded: list[object] = []
    samples_left = max_samples
    labels_left = max_labels
    truncated = len(series) > max_series
    for member in series[:max_series]:
        metric = member["metric"]
        samples = member["values"]
        if not isinstance(metric, Mapping) or not isinstance(samples, list):
            raise TypeError("normalized Prometheus member was invalid")
        label_items = sorted(metric.items(), key=lambda item: str(item[0]))
        selected_labels = label_items[:labels_left]
        selected_samples = samples[:samples_left]
        truncated = (
            truncated
            or len(selected_labels) < len(label_items)
            or len(selected_samples) < len(samples)
        )
        bounded.append(
            {
                "metric": {str(key): value for key, value in selected_labels},
                "values": selected_samples,
            }
        )
        labels_left -= len(selected_labels)
        samples_left -= len(selected_samples)
    return bounded, truncated


def _bounded_prometheus_result(
    series: list[object],
    *,
    evidence_ref: EvidenceRef,
    already_truncated: bool,
    max_bytes: int,
) -> ToolResult:
    byte_truncated = False
    while True:
        truncated = already_truncated or byte_truncated
        result = ToolResult.succeeded(
            summary=f"Prometheus returned {len(series)} bounded series.",
            data={"series": series},
            evidence_refs=(evidence_ref,),
            warnings=("truncated",) if truncated else (),
        )
        if tool_result_json_size(result) <= max_bytes:
            return result
        if not _prune_prometheus_series(series):
            return result_too_large_failure(
                error_code="prometheus_result_too_large",
                max_bytes=max_bytes,
            )
        byte_truncated = True


def _prune_prometheus_series(series: list[object]) -> bool:
    if not series:
        return False
    member = series[-1]
    if not isinstance(member, dict):
        series.pop()
        return True
    values = member.get("values")
    metric = member.get("metric")
    if isinstance(values, list) and values:
        values.pop()
    elif isinstance(metric, dict) and metric:
        metric.pop(next(reversed(metric)))
    else:
        series.pop()
    return True
