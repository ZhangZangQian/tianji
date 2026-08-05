"""Run the live Kind pilot against the production control-plane HTTP boundary."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from time import monotonic
from typing import Final, NoReturn, cast
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, urlsplit, urlunsplit
from urllib.request import Request, urlopen

_HTTP_CONTROL_PLANE_URL_ENV: Final = "TIANJI_PILOT_CONTROL_PLANE_HTTP_URL"
_WEBSOCKET_CONTROL_PLANE_URL_ENV: Final = "TIANJI_PILOT_CONTROL_PLANE_URL"
_WEBHOOK_TOKEN_ENV: Final = "TIANJI_PILOT_ALERTMANAGER_WEBHOOK_TOKEN"
_RUNS_BEARER_TOKEN_ENV: Final = "TIANJI_PILOT_RUNS_BEARER_TOKEN"
_TIMEOUT_ENV: Final = "TIANJI_PILOT_RUN_TIMEOUT_SECONDS"
_USER_AGENT: Final = "tianji-kind-pilot-acceptance/1"
_MAX_RESPONSE_BYTES: Final = 1_048_576
_SUCCESS_OUTCOMES: Final = frozenset({"completed", "responded"})
_REQUIRED_EXECUTORS: Final = frozenset(
    {("cluster-a", "executor-cluster-a"), ("cluster-b", "executor-cluster-b")}
)


class AcceptanceError(RuntimeError):
    """A safe, non-secret-bearing live acceptance failure."""


@dataclass(frozen=True)
class AcceptanceSettings:
    control_plane_base_url: str
    webhook_token: str
    runs_bearer_token: str
    timeout_seconds: float


def main() -> None:
    try:
        settings = _settings_from_environment(os.environ)
        _require_connected_executors(settings)
        run_id = _post_alert(settings)
        _wait_for_success(settings, run_id)
    except AcceptanceError as exc:
        print(f"Kind pilot acceptance failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print("Control-plane alert run completed successfully.")


def _settings_from_environment(environment: Mapping[str, str]) -> AcceptanceSettings:
    webhook_token = _required_secret(environment, _WEBHOOK_TOKEN_ENV)
    runs_bearer_token = _required_secret(environment, _RUNS_BEARER_TOKEN_ENV)
    configured_http_url = environment.get(_HTTP_CONTROL_PLANE_URL_ENV)
    if configured_http_url:
        base_url = _http_base_url(configured_http_url)
    else:
        websocket_url = environment.get(_WEBSOCKET_CONTROL_PLANE_URL_ENV)
        if not websocket_url:
            _fail(
                f"{_HTTP_CONTROL_PLANE_URL_ENV} is required "
                f"(or a safe {_WEBSOCKET_CONTROL_PLANE_URL_ENV} value to derive it)"
            )
        base_url = _base_url_from_executor_websocket(websocket_url)
    return AcceptanceSettings(
        control_plane_base_url=base_url,
        webhook_token=webhook_token,
        runs_bearer_token=runs_bearer_token,
        timeout_seconds=_timeout_seconds(environment),
    )


def _required_secret(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name)
    if not value:
        _fail(f"{name} is required")
    return value


def _timeout_seconds(environment: Mapping[str, str]) -> float:
    raw = environment.get(_TIMEOUT_ENV, "180")
    try:
        timeout = float(raw)
    except ValueError:
        _fail(f"{_TIMEOUT_ENV} must be a positive number")
    if timeout <= 0:
        _fail(f"{_TIMEOUT_ENV} must be a positive number")
    return timeout


def _http_base_url(value: str) -> str:
    parsed = _safe_url(value, allowed_schemes=frozenset({"http", "https"}))
    if parsed.path not in {"", "/"}:
        _fail(f"{_HTTP_CONTROL_PLANE_URL_ENV} must be an HTTP base URL without a path")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def _base_url_from_executor_websocket(value: str) -> str:
    parsed = _safe_url(value, allowed_schemes=frozenset({"ws", "wss"}))
    if parsed.path != "/v1/executors/connect":
        _fail(
            f"{_WEBSOCKET_CONTROL_PLANE_URL_ENV} can be derived only from "
            "the /v1/executors/connect endpoint"
        )
    scheme = "https" if parsed.scheme == "wss" else "http"
    return urlunsplit((scheme, parsed.netloc, "", "", ""))


def _safe_url(value: str, *, allowed_schemes: frozenset[str]) -> SplitResult:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        _fail("control-plane URL is invalid")
    if (
        parsed.scheme not in allowed_schemes
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or port is not None and not 0 < port < 65536
    ):
        _fail("control-plane URL must be a non-secret URL without credentials, query, or fragment")
    return parsed


def _post_alert(settings: AcceptanceSettings) -> str:
    payload = json.dumps(_alertmanager_fixture(), separators=(",", ":")).encode("utf-8")
    request = Request(
        f"{settings.control_plane_base_url}/v1/alerts/alertmanager",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Tianji-Webhook-Token": settings.webhook_token,
            "User-Agent": _USER_AGENT,
        },
    )
    response = _request(request, timeout_seconds=settings.timeout_seconds)
    if response.status != 202:
        _fail(f"Alertmanager endpoint returned HTTP {response.status}")
    return _run_id(response.payload)


def _require_connected_executors(settings: AcceptanceSettings) -> None:
    request = Request(
        f"{settings.control_plane_base_url}/v1/admin/executors",
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {settings.runs_bearer_token}",
            "User-Agent": _USER_AGENT,
        },
    )
    try:
        with urlopen(request, timeout=settings.timeout_seconds) as response:
            if response.status != 200:
                _fail(f"Executor health endpoint returned HTTP {response.status}")
            payload = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        _fail(f"Executor health endpoint returned HTTP {exc.code}")
    except URLError:
        _fail("Executor health endpoint could not be reached")
    except TimeoutError:
        _fail("Executor health endpoint timed out")
    if len(payload) > _MAX_RESPONSE_BYTES:
        _fail("Executor health response exceeded the size limit")
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        _fail("Executor health endpoint returned invalid JSON")
    if not isinstance(decoded, list):
        _fail("Executor health endpoint returned an invalid JSON array")
    observed: set[tuple[str, str]] = set()
    for entry in decoded:
        if not isinstance(entry, Mapping):
            _fail("Executor health endpoint returned an invalid entry")
        cluster_id = entry.get("cluster_id")
        executor_id = entry.get("executor_id")
        if (
            not isinstance(cluster_id, str)
            or not isinstance(executor_id, str)
            or entry.get("connected") is not True
            or (cluster_id, executor_id) not in _REQUIRED_EXECUTORS
            or (cluster_id, executor_id) in observed
        ):
            _fail("Required Executors are not uniquely connected")
        observed.add((cluster_id, executor_id))
    if observed != _REQUIRED_EXECUTORS:
        _fail("Required Executors are not uniquely connected")


def _request(request: Request, *, timeout_seconds: float) -> _Response:
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            status = response.status
            payload = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        _fail(f"control-plane endpoint returned HTTP {exc.code}")
    except URLError:
        _fail("control-plane endpoint could not be reached")
    except TimeoutError:
        _fail("control-plane request timed out")
    if len(payload) > _MAX_RESPONSE_BYTES:
        _fail("control-plane response exceeded the size limit")
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        _fail("control-plane endpoint returned invalid JSON")
    if not isinstance(decoded, Mapping):
        _fail("control-plane endpoint returned an invalid JSON object")
    return _Response(status=status, payload=decoded)


@dataclass(frozen=True)
class _Response:
    status: int
    payload: Mapping[str, object]


def _run_id(payload: Mapping[str, object]) -> str:
    results = payload.get("results")
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], Mapping):
        _fail("Alertmanager response did not contain exactly one result")
    result = cast(Mapping[str, object], results[0])
    if result.get("created_new_run") is not True:
        _fail("Alertmanager response did not create a new run")
    run_id = result.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        _fail("Alertmanager response did not contain a run ID")
    return run_id


def _wait_for_success(settings: AcceptanceSettings, run_id: str) -> None:
    request = Request(
        f"{settings.control_plane_base_url}/v1/runs/{run_id}/events",
        headers={
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {settings.runs_bearer_token}",
            "User-Agent": _USER_AGENT,
        },
    )
    deadline = monotonic() + settings.timeout_seconds
    try:
        with urlopen(request, timeout=settings.timeout_seconds) as response:
            if response.status != 200:
                _fail(f"run event endpoint returned HTTP {response.status}")
            _consume_sse(response, deadline=deadline)
    except HTTPError as exc:
        _fail(f"run event endpoint returned HTTP {exc.code}")
    except URLError:
        _fail("run event endpoint could not be reached")
    except TimeoutError:
        _fail("run did not reach terminal success before the timeout")


def _consume_sse(response: object, *, deadline: float) -> None:
    data_lines: list[str] = []
    for line in _response_lines(response):
        if monotonic() >= deadline:
            _fail("run did not reach terminal success before the timeout")
        if line == "":
            if _consume_event(data_lines):
                return
            data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line.removeprefix("data:").lstrip())
    if _consume_event(data_lines):
        return
    _fail("run event stream ended before terminal success")


def _response_lines(response: object) -> Iterator[str]:
    readable = cast(Iterator[bytes], response)
    for raw_line in readable:
        try:
            yield raw_line.decode("utf-8").rstrip("\r\n")
        except UnicodeDecodeError:
            _fail("run event stream contained invalid UTF-8")


def _consume_event(data_lines: list[str]) -> bool:
    if not data_lines:
        return False
    try:
        payload = json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        _fail("run event stream contained invalid JSON")
    if not isinstance(payload, Mapping):
        _fail("run event stream contained an invalid event")
    event_type = payload.get("type")
    if event_type == "run_failed":
        _fail("run reported failure")
    if event_type != "run_finished":
        return False
    outcome = payload.get("outcome")
    if outcome in _SUCCESS_OUTCOMES:
        _require_verified_operation(payload.get("operation"))
        return True
    _fail("run reached a non-success terminal outcome")


def _require_verified_operation(value: object) -> None:
    if not isinstance(value, Mapping) or value.get("outcome") != "verified":
        _fail("run completed without a verified Operation")
    evidence_references = value.get("evidence_references")
    if (
        not isinstance(evidence_references, list)
        or not evidence_references
        or any(not isinstance(reference, str) or not reference for reference in evidence_references)
    ):
        _fail("verified Operation did not contain evidence references")


def _alertmanager_fixture() -> dict[str, object]:
    labels = {
        "alertname": "PilotWorkloadUnavailable",
        "cluster": "cluster-a",
        "namespace": "payments",
        "service": "payments",
        "severity": "critical",
    }
    annotations = {"summary": "Payments workload unavailable"}
    return {
        "version": "4",
        "groupKey": '{}:{alertname="PilotWorkloadUnavailable"}',
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "tianji",
        "groupLabels": {"alertname": "PilotWorkloadUnavailable"},
        "commonLabels": labels,
        "commonAnnotations": annotations,
        "externalURL": "https://alertmanager.example.test",
        "notification_reason": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": labels,
                "annotations": annotations,
                "startsAt": "2026-08-01T00:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "https://prometheus.example.test/graph?g0.expr=up",
                "fingerprint": "kind-pilot-cluster-a-payments-unavailable",
            }
        ],
    }


def _fail(message: str) -> NoReturn:
    raise AcceptanceError(message)


if __name__ == "__main__":
    main()
