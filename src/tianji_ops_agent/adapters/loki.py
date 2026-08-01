"""Bounded Loki query adapter."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from tianji_ops_agent.adapters._safe_results import bound_strings
from tianji_ops_agent.domain.models import ToolResult
from tianji_ops_agent.evidence.store import EvidenceStore


class LokiAdapter:
    """Translate Loki range queries into redacted, globally line-bounded ToolResults."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        auth_headers: Mapping[str, str],
        timeout: float,
        evidence_store: EvidenceStore,
        max_lines: int = 200,
        max_line_bytes: int = 4_096,
    ) -> None:
        if max_lines <= 0:
            raise ValueError("maximum Loki lines must be positive")
        if max_line_bytes <= 0:
            raise ValueError("maximum Loki line size must be positive")
        if timeout <= 0:
            raise ValueError("Loki timeout must be positive")
        if not base_url.strip():
            raise ValueError("Loki base URL must not be blank")
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._auth_headers = dict(auth_headers)
        self._timeout = timeout
        self._evidence_store = evidence_store
        self._max_lines = max_lines
        self._max_line_bytes = max_line_bytes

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
        except httpx.HTTPError:
            return ToolResult.failed(
                error_code="loki_request_failed",
                retryable=True,
                summary="Loki query failed.",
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

        bounded_streams, lines_truncated = _bound_stream_lines(streams, self._max_lines)
        safe_value = self._evidence_store.redact_for_agent(bounded_streams)
        safe_value, value_truncated = bound_strings(
            safe_value,
            max_bytes=self._max_line_bytes,
        )
        if not isinstance(safe_value, list):
            raise TypeError("redacted Loki streams must remain a list")
        evidence_ref = self._evidence_store.put(
            source="loki",
            content=response.content,
            locator=f"{self._base_url}/loki/api/v1/query_range",
            query={"expression": expression, "start": start, "end": end},
        )
        evidence_truncated = self._evidence_store.read_redacted(evidence_ref).truncated
        truncated = lines_truncated or value_truncated or evidence_truncated
        line_count = sum(
            len(stream.get("values", []))
            for stream in safe_value
            if isinstance(stream, Mapping)
        )
        return ToolResult.succeeded(
            summary=f"Loki returned {line_count} bounded log lines.",
            data={"streams": safe_value},
            evidence_refs=(evidence_ref,),
            warnings=("truncated",) if truncated else (),
        )


def _loki_streams(payload: object) -> list[object]:
    if not isinstance(payload, Mapping) or payload.get("status") != "success":
        raise ValueError("Loki response was not successful")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise TypeError("Loki response data was missing")
    result = data.get("result")
    if not isinstance(result, list):
        raise TypeError("Loki response streams were missing")
    return list(result)


def _bound_stream_lines(streams: list[object], limit: int) -> tuple[list[object], bool]:
    bounded: list[object] = []
    accepted = 0
    seen = 0
    for item in streams:
        if not isinstance(item, Mapping):
            continue
        values = item.get("values")
        if not isinstance(values, list):
            continue
        selected: list[object] = []
        for value in values:
            seen += 1
            if accepted < limit:
                selected.append(value)
                accepted += 1
        if selected:
            bounded.append({"stream": item.get("stream", {}), "values": selected})
    return bounded, seen > accepted
