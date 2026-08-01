"""Credential-safe HTTP failure normalization for observability adapters."""

from __future__ import annotations

import httpx

from tianji_ops_agent.domain.models import ToolResult


def http_failure(*, service: str, error_code: str, error: httpx.HTTPError) -> ToolResult:
    """Classify retryability without copying URLs, headers, or response bodies."""
    retryable = isinstance(error, httpx.TransportError)
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        retryable = status in {408, 425, 429} or status >= 500
    return ToolResult.failed(
        error_code=error_code,
        retryable=retryable,
        summary=f"{service} query failed.",
    )
