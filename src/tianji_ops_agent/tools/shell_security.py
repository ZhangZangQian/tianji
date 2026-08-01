"""Deterministic credential and size checks shared by shell tool boundaries."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import PurePath

from tianji_ops_agent.evidence.redaction import Redactor, sensitive_key_kind

MAX_SHELL_SCRIPT_BYTES = 32 * 1024

_GENERIC_SENSITIVE_FLAGS = frozenset(
    {
        "--authorization",
        "--token",
        "--password",
        "--kubeconfig",
        "--client-key",
        "--client-certificate",
        "--certificate-authority",
    }
)
_CURL_SENSITIVE_FLAGS = frozenset(
    {
        "-H",
        "--header",
        "-u",
        "--user",
        "--oauth2-bearer",
        "--proxy-header",
        "--proxy-user",
    }
)
_COMPACT_SENSITIVE_ENV_KEYS = frozenset({"KUBECONFIG", "PGPASSWORD"})
_SCRIPT_ASSIGNMENT = re.compile(r"(?im)(?:^|[\s;])(?:export\s+)?(?P<key>[A-Za-z_][A-Za-z0-9_]*)=")
_KUBECONFIG_CONTENT = re.compile(r"(?is)\bapiVersion\s*:\s*v1\b.*\bclusters\s*:")
_SERVICE_ACCOUNT_PATH = "/var/run/secrets/kubernetes.io/serviceaccount"
_SCRIPT_CREDENTIAL_FLAG = re.compile(
    r"(?i)(?:\bcurl\s+[^\n]*?(?:\s-(?:H|u)(?:\s|=|\S)|"
    r"\s--(?:header|user|oauth2-bearer|proxy-header|proxy-user)(?:\s|=)))|"
    r"(?:\b(?:curl|kubectl)\s+[^\n]*?(?:\s--(?:authorization|kubeconfig|token|password|"
    r"client-key|client-certificate|certificate-authority)(?:\s|=)))"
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
    executable = _effective_executable(command)
    for argument in command:
        lowered = argument.lower()
        if _SERVICE_ACCOUNT_PATH in argument:
            return True
        if any(
            lowered == flag or lowered.startswith(f"{flag}=") for flag in _GENERIC_SENSITIVE_FLAGS
        ):
            return True
        if executable == "curl" and _curl_argument_contains_credentials(argument):
            return True
        if _assignment_contains_credentials(argument):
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
        or _SERVICE_ACCOUNT_PATH in script
        or _KUBECONFIG_CONTENT.search(script) is not None
        or any(
            _sensitive_assignment_key(match.group("key"))
            for match in _SCRIPT_ASSIGNMENT.finditer(script)
        )
        or _SCRIPT_CREDENTIAL_FLAG.search(script) is not None
    )


def _effective_executable(command: Sequence[str]) -> str:
    if not command:
        return ""
    executable = PurePath(command[0]).name.lower()
    if executable != "env":
        return executable
    index = 1
    while index < len(command):
        argument = command[index]
        if argument == "--":
            index += 1
            break
        if "=" in argument and not argument.startswith("="):
            index += 1
            continue
        if argument in {"-i", "--ignore-environment", "-0", "--null"}:
            index += 1
            continue
        if argument in {"-u", "--unset", "-C", "--chdir"}:
            index += 2
            continue
        if argument.startswith(("--unset=", "--chdir=")):
            index += 1
            continue
        break
    if index >= len(command):
        return ""
    return PurePath(command[index]).name.lower()


def _curl_argument_contains_credentials(argument: str) -> bool:
    lowered = argument.lower()
    for flag in _CURL_SENSITIVE_FLAGS:
        normalized = flag.lower()
        if lowered == normalized or lowered.startswith(f"{normalized}="):
            return True
    return lowered.startswith(("-u", "-h")) and len(lowered) > 2


def _assignment_contains_credentials(argument: str) -> bool:
    key, separator, _ = argument.partition("=")
    return bool(separator) and _sensitive_assignment_key(key)


def _sensitive_assignment_key(key: str) -> bool:
    return key.upper() in _COMPACT_SENSITIVE_ENV_KEYS or sensitive_key_kind(key) is not None
