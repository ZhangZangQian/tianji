"""Deterministic credential and size checks shared by shell tool boundaries."""

from __future__ import annotations

import re
from collections.abc import Sequence

from tianji_ops_agent.evidence.redaction import Redactor

MAX_SHELL_SCRIPT_BYTES = 32 * 1024

_SENSITIVE_FLAGS = frozenset(
    {
        "--header",
        "-u",
        "--user",
        "--authorization",
        "--token",
        "--password",
        "--kubeconfig",
        "--client-key",
        "--client-certificate",
        "--certificate-authority",
    }
)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)^(?:[A-Za-z_][A-Za-z0-9_]*_)?"
    r"(?:api_?key|authorization|token|secret|password|passwd|cookie|credential)s?="
)
_SCRIPT_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?im)^\s*(?:export\s+)?(?:[A-Za-z_][A-Za-z0-9_]*_)?"
    r"(?:api_?key|authorization|token|secret|password|passwd|cookie|credential)s?="
)
_KUBECONFIG_CONTENT = re.compile(r"(?is)\bapiVersion\s*:\s*v1\b.*\bclusters\s*:")
_SCRIPT_CREDENTIAL_FLAG = re.compile(
    r"(?i)(?:\bcurl\s+[^\n]*?(?:\s-u(?:\s|=)|\s--user(?:\s|=)))|"
    r"(?:\b(?:curl|kubectl)\s+[^\n]*?(?:\s-H(?:\s|=)|\s--header(?:\s|=)|"
    r"\s--kubeconfig(?:\s|=)|\s--token(?:\s|=)|\s--password(?:\s|=)))"
)


def validate_shell_payload(
    command: Sequence[str],
    script: str | None,
    *,
    max_script_bytes: int = MAX_SHELL_SCRIPT_BYTES,
) -> None:
    """Reject credential-bearing argv/scripts without echoing the sensitive value."""
    if script is not None and len(script.encode("utf-8")) > max_script_bytes:
        raise ValueError("shell script exceeds the maximum size")
    if _argv_contains_credentials(command) or _script_contains_credentials(script):
        raise ValueError("shell payload contains prohibited credential material")


def _argv_contains_credentials(command: Sequence[str]) -> bool:
    for argument in command:
        lowered = argument.lower()
        if argument == "-H" or lowered in _SENSITIVE_FLAGS:
            return True
        if any(
            lowered.startswith(f"{flag}=") for flag in _SENSITIVE_FLAGS if flag.startswith("--")
        ):
            return True
        if lowered.startswith("-u") and len(lowered) > 2:
            return True
        if _SENSITIVE_ASSIGNMENT.match(argument) is not None:
            return True
        if _KUBECONFIG_CONTENT.search(argument) is not None:
            return True
        if Redactor().redact(argument).findings:
            return True
    return False


def _script_contains_credentials(script: str | None) -> bool:
    if script is None:
        return False
    return (
        bool(Redactor().redact(script).findings)
        or _KUBECONFIG_CONTENT.search(script) is not None
        or _SCRIPT_SENSITIVE_ASSIGNMENT.search(script) is not None
        or _SCRIPT_CREDENTIAL_FLAG.search(script) is not None
    )
