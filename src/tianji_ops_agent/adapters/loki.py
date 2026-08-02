"""Bounded Loki query adapter."""

from __future__ import annotations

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


class LokiAdapter:
    """Translate Loki range queries into redacted, globally line-bounded ToolResults."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        auth_headers: Mapping[str, str],
        timeout: float,
        evidence_store: EvidenceStoreLike,
        max_streams: int = 100,
        max_lines: int = 200,
        max_labels: int = 1_000,
        max_line_bytes: int = 4_096,
        max_result_bytes: int = 65_536,
    ) -> None:
        if max_streams <= 0:
            raise ValueError("maximum Loki streams must be positive")
        if max_lines <= 0:
            raise ValueError("maximum Loki lines must be positive")
        if max_labels <= 0:
            raise ValueError("maximum Loki labels must be positive")
        if max_line_bytes <= 0:
            raise ValueError("maximum Loki line size must be positive")
        if timeout <= 0:
            raise ValueError("Loki timeout must be positive")
        if not base_url.strip():
            raise ValueError("Loki base URL must not be blank")
        if max_result_bytes < MIN_TOOL_RESULT_BYTES:
            raise ValueError("maximum Loki result size is too small")
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._auth_headers = dict(auth_headers)
        self._timeout = timeout
        self._evidence_store = evidence_store
        self._max_streams = max_streams
        self._max_lines = max_lines
        self._max_labels = max_labels
        self._max_line_bytes = max_line_bytes
        self._max_result_bytes = max_result_bytes

    async def query(self, *, expression: str, start: str, end: str) -> ToolResult:
        """Execute one LogQL range query with a total line limit across all streams."""
        try:
            response = await self._client.get(
                f"{self._base_url}/loki/api/v1/query_range",
                params={
                    "query": expression,
                    "start": start,
                    "end": end,
                    "limit": str(self._max_lines + 1),
                },
                headers=self._auth_headers,
                timeout=self._timeout,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            return http_failure(
                service="Loki",
                error_code="loki_request_failed",
                error=exc,
            )
        try:
            payload = response.json()
            streams = _loki_streams(payload)
        except (TypeError, ValueError):
            return ToolResult.failed(
                error_code="loki_invalid_response",
                retryable=False,
                summary="Loki returned an invalid response.",
            )

        bounded_streams, semantic_truncated = _bound_loki_streams(
            streams,
            max_streams=self._max_streams,
            max_lines=self._max_lines,
            max_labels=self._max_labels,
        )
        safe_value = self._evidence_store.redact_for_agent(bounded_streams)
        safe_value, value_truncated = bound_strings(
            safe_value,
            max_bytes=self._max_line_bytes,
        )
        if not isinstance(safe_value, list):
            raise TypeError("redacted Loki streams must remain a list")
        evidence_ref = await put_evidence(
            self._evidence_store,
            source="loki",
            content=response.content,
            locator=f"{self._base_url}/loki/api/v1/query_range",
            query={"expression": expression, "start": start, "end": end},
        )
        evidence_truncated = (
            await read_redacted_evidence(self._evidence_store, evidence_ref)
        ).truncated
        return _bounded_loki_result(
            safe_value,
            evidence_ref=evidence_ref,
            already_truncated=semantic_truncated or value_truncated or evidence_truncated,
            max_bytes=self._max_result_bytes,
        )


def _loki_streams(payload: object) -> list[dict[str, object]]:
    if not isinstance(payload, Mapping) or payload.get("status") != "success":
        raise ValueError("Loki response was not successful")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise TypeError("Loki response data was missing")
    if data.get("resultType") != "streams":
        raise ValueError("Loki range response type was invalid")
    result = data.get("result")
    if not isinstance(result, list):
        raise TypeError("Loki response streams were missing")
    normalized: list[dict[str, object]] = []
    for member in result:
        if not isinstance(member, Mapping):
            raise TypeError("Loki stream member was invalid")
        labels = _loki_labels(member.get("stream"))
        values = member.get("values")
        if not isinstance(values, list):
            raise TypeError("Loki stream values were invalid")
        normalized_values = [_loki_line(value) for value in values]
        normalized.append({"stream": labels, "values": normalized_values})
    return normalized


def _loki_labels(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("Loki stream labels were invalid")
    normalized: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise TypeError("Loki stream labels were invalid")
        normalized[key] = item
    return normalized


def _loki_line(value: object) -> list[str]:
    if not isinstance(value, list | tuple) or len(value) != 2:
        raise TypeError("Loki log line was invalid")
    timestamp, line = value
    if not isinstance(timestamp, str) or not isinstance(line, str):
        raise TypeError("Loki log line values were invalid")
    return [timestamp, line]


def _bound_loki_streams(
    streams: list[dict[str, object]],
    *,
    max_streams: int,
    max_lines: int,
    max_labels: int,
) -> tuple[list[object], bool]:
    bounded: list[object] = []
    lines_left = max_lines
    labels_left = max_labels
    truncated = len(streams) > max_streams
    for item in streams[:max_streams]:
        labels = item["stream"]
        values = item.get("values")
        if not isinstance(labels, Mapping) or not isinstance(values, list):
            raise TypeError("normalized Loki stream was invalid")
        label_items = sorted(labels.items(), key=lambda pair: str(pair[0]))
        selected_labels = label_items[:labels_left]
        selected_values = values[:lines_left]
        truncated = (
            truncated
            or len(selected_labels) < len(label_items)
            or len(selected_values) < len(values)
        )
        bounded.append(
            {
                "stream": {str(key): value for key, value in selected_labels},
                "values": selected_values,
            }
        )
        labels_left -= len(selected_labels)
        lines_left -= len(selected_values)
    return bounded, truncated


def _bounded_loki_result(
    streams: list[object],
    *,
    evidence_ref: EvidenceRef,
    already_truncated: bool,
    max_bytes: int,
) -> ToolResult:
    byte_truncated = False
    while True:
        line_count = sum(
            len(stream.get("values", [])) for stream in streams if isinstance(stream, Mapping)
        )
        truncated = already_truncated or byte_truncated
        result = ToolResult.succeeded(
            summary=f"Loki returned {line_count} bounded log lines.",
            data={"streams": streams},
            evidence_refs=(evidence_ref,),
            warnings=("truncated",) if truncated else (),
        )
        if tool_result_json_size(result) <= max_bytes:
            return result
        if not _prune_loki_streams(streams):
            return result_too_large_failure(
                error_code="loki_result_too_large",
                max_bytes=max_bytes,
            )
        byte_truncated = True


def _prune_loki_streams(streams: list[object]) -> bool:
    if not streams:
        return False
    member = streams[-1]
    if not isinstance(member, dict):
        streams.pop()
        return True
    values = member.get("values")
    labels = member.get("stream")
    if isinstance(values, list) and values:
        values.pop()
    elif isinstance(labels, dict) and labels:
        labels.pop(next(reversed(labels)))
    else:
        streams.pop()
    return True
