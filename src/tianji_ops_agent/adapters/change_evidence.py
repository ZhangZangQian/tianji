"""Deterministic fixture-backed change evidence adapter for the MVP."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from tianji_ops_agent.adapters._safe_results import bound_strings
from tianji_ops_agent.domain.models import ToolResult
from tianji_ops_agent.evidence.store import EvidenceStore


class ChangeEvidenceAdapter:
    """Filter administrator-provided fixtures through the production evidence contract."""

    def __init__(
        self,
        *,
        fixtures: Sequence[Mapping[str, object]],
        evidence_store: EvidenceStore,
        max_results: int = 100,
        max_value_bytes: int = 4_096,
    ) -> None:
        if max_results <= 0:
            raise ValueError("maximum change evidence results must be positive")
        if max_value_bytes <= 0:
            raise ValueError("maximum change evidence value size must be positive")
        self._fixtures = tuple(dict(item) for item in fixtures)
        self._evidence_store = evidence_store
        self._max_results = max_results
        self._max_value_bytes = max_value_bytes

    async def search(
        self,
        *,
        cluster: str,
        workload: str,
        start: datetime | str,
        end: datetime | str,
    ) -> ToolResult:
        """Return exact-scope fixtures in stable chronological order, inclusive of bounds."""
        try:
            start_at = _timestamp(start)
            end_at = _timestamp(end)
        except (TypeError, ValueError):
            return ToolResult.failed(
                error_code="invalid_time_range",
                retryable=False,
                summary="Change evidence time range is invalid.",
            )
        if start_at > end_at:
            return ToolResult.failed(
                error_code="invalid_time_range",
                retryable=False,
                summary="Change evidence time range is invalid.",
            )
        try:
            matches = [
                fixture
                for fixture in self._fixtures
                if fixture.get("cluster") == cluster
                and fixture.get("workload") == workload
                and start_at <= _timestamp(fixture.get("occurred_at")) <= end_at
            ]
            matches.sort(key=_fixture_sort_key)
        except (TypeError, ValueError):
            return ToolResult.failed(
                error_code="change_evidence_invalid_fixture",
                retryable=False,
                summary="Change evidence fixtures are invalid.",
            )
        bounded_matches = matches[: self._max_results]
        safe_value = self._evidence_store.redact_for_agent(bounded_matches)
        safe_value, value_truncated = bound_strings(
            safe_value,
            max_bytes=self._max_value_bytes,
        )
        if not isinstance(safe_value, list):
            raise TypeError("redacted change evidence must remain a list")
        evidence_ref = self._evidence_store.put(
            source="change",
            content=matches,
            locator="change://fixtures",
            query={
                "cluster": cluster,
                "workload": workload,
                "start": start_at.isoformat(),
                "end": end_at.isoformat(),
            },
        )
        evidence_truncated = self._evidence_store.read_redacted(evidence_ref).truncated
        truncated = len(matches) > self._max_results or value_truncated or evidence_truncated
        return ToolResult.succeeded(
            summary=f"Change evidence returned {len(safe_value)} bounded changes.",
            data={"changes": safe_value},
            evidence_refs=(evidence_ref,),
            warnings=("truncated",) if truncated else (),
        )


def _timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        raise TypeError("change evidence timestamp is missing")
    if parsed.tzinfo is None:
        raise ValueError("change evidence timestamps must include a timezone")
    return parsed.astimezone(UTC)


def _fixture_sort_key(value: Mapping[str, object]) -> tuple[datetime, str, str]:
    return (
        _timestamp(value.get("occurred_at")),
        str(value.get("id", "")),
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str),
    )
