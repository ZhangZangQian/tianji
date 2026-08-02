"""Deterministic fixture-backed change evidence adapter for the MVP."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from tianji_ops_agent.adapters._safe_results import (
    MIN_TOOL_RESULT_BYTES,
    result_too_large_failure,
    tool_result_json_size,
)
from tianji_ops_agent.domain.models import EvidenceRef, ToolResult
from tianji_ops_agent.evidence.bounds import (
    JsonBounder,
    JsonBounds,
    bound_text,
)
from tianji_ops_agent.evidence.store import (
    EvidenceStoreLike,
    put_evidence,
    read_redacted_evidence,
)

_REQUIRED_CHANGE_FIELDS = ("id", "cluster", "workload", "occurred_at")
_RESERVED_CHANGE_FIELDS = frozenset((*_REQUIRED_CHANGE_FIELDS, "summary"))


class ChangeEvidenceAdapter:
    """Filter administrator-provided fixtures through the production evidence contract."""

    def __init__(
        self,
        *,
        fixtures: Sequence[Mapping[str, object]],
        evidence_store: EvidenceStoreLike,
        max_results: int = 100,
        max_nested_items: int = 1_000,
        max_mapping_items: int = 100,
        max_depth: int = 8,
        max_value_bytes: int = 4_096,
        max_result_bytes: int = 65_536,
    ) -> None:
        if max_results <= 0:
            raise ValueError("maximum change evidence results must be positive")
        if max_value_bytes <= 0:
            raise ValueError("maximum change evidence value size must be positive")
        if max_result_bytes < MIN_TOOL_RESULT_BYTES:
            raise ValueError("maximum change evidence result size is too small")
        self._fixtures = tuple(dict(item) for item in fixtures)
        self._evidence_store = evidence_store
        self._max_results = max_results
        self._max_value_bytes = max_value_bytes
        self._max_result_bytes = max_result_bytes
        self._nested_bounds = JsonBounds(
            max_total_items=max_nested_items,
            max_mapping_items=max_mapping_items,
            max_depth=max_depth,
            max_string_bytes=max_value_bytes,
        )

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
        try:
            safe_value = self._evidence_store.redact_for_agent(bounded_matches)
            if not isinstance(safe_value, list):
                raise TypeError("redacted change evidence must remain a list")
            safe_value, value_truncated = _bound_change_items(
                safe_value,
                bounds=self._nested_bounds,
                max_value_bytes=self._max_value_bytes,
            )
        except (TypeError, ValueError):
            return ToolResult.failed(
                error_code="change_evidence_invalid_fixture",
                retryable=False,
                summary="Change evidence fixtures are invalid.",
            )
        evidence_ref = await put_evidence(
            self._evidence_store,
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
        evidence_truncated = (
            await read_redacted_evidence(self._evidence_store, evidence_ref)
        ).truncated
        return _bounded_change_result(
            safe_value,
            evidence_ref=evidence_ref,
            already_truncated=(
                len(matches) > self._max_results or value_truncated or evidence_truncated
            ),
            max_bytes=self._max_result_bytes,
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


def _bound_change_items(
    values: list[object],
    *,
    bounds: JsonBounds,
    max_value_bytes: int,
) -> tuple[list[object], bool]:
    bounder = JsonBounder(bounds)
    bounded: list[object] = []
    truncated = False
    for value in values:
        if not isinstance(value, Mapping):
            raise TypeError("redacted change evidence member was invalid")
        required: dict[str, object] = {}
        for field in _REQUIRED_CHANGE_FIELDS:
            item = value.get(field)
            if not isinstance(item, str):
                raise TypeError("change evidence required field was invalid")
            required[field], item_truncated = bound_text(item, max_bytes=max_value_bytes)
            truncated = truncated or item_truncated
        summary = value.get("summary")
        if summary is not None:
            if not isinstance(summary, str):
                raise TypeError("change evidence summary was invalid")
            required["summary"], summary_truncated = bound_text(
                summary,
                max_bytes=max_value_bytes,
            )
            truncated = truncated or summary_truncated
        extras = {
            str(key): item
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in _RESERVED_CHANGE_FIELDS
        }
        bounded_extras = bounder.bound(extras)
        if not isinstance(bounded_extras, Mapping):
            raise TypeError("bounded change evidence extras were invalid")
        required.update(bounded_extras)
        bounded.append(required)
    return bounded, truncated or bounder.truncated


def _bounded_change_result(
    changes: list[object],
    *,
    evidence_ref: EvidenceRef,
    already_truncated: bool,
    max_bytes: int,
) -> ToolResult:
    byte_truncated = False
    while True:
        truncated = already_truncated or byte_truncated
        result = ToolResult.succeeded(
            summary=f"Change evidence returned {len(changes)} bounded changes.",
            data={"changes": changes},
            evidence_refs=(evidence_ref,),
            warnings=("truncated",) if truncated else (),
        )
        if tool_result_json_size(result) <= max_bytes:
            return result
        if not changes:
            return result_too_large_failure(
                error_code="change_evidence_result_too_large",
                max_bytes=max_bytes,
            )
        changes.pop()
        byte_truncated = True
