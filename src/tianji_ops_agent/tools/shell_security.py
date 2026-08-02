"""Deterministic credential and size checks shared by shell tool boundaries."""

from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from pathlib import PurePath
from typing import Literal

from pydantic import ValidationError
from pydantic_core import InitErrorDetails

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
_ENVIRONMENT_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_ENV_NO_OPERAND_OPTIONS = frozenset({"-0", "--debug", "--ignore-environment", "--null", "-i", "-v"})
_MAX_ENV_WRAPPER_DEPTH = 16
_SHELL_INTERPRETERS = frozenset({"ash", "bash", "dash", "sh", "zsh"})
_BASH_LONG_OPTIONS = frozenset(
    {
        "--debug",
        "--debugger",
        "--dump-po-strings",
        "--dump-strings",
        "--help",
        "--login",
        "--noediting",
        "--noprofile",
        "--norc",
        "--posix",
        "--protected",
        "--restricted",
        "--verbose",
        "--version",
        "--wordexp",
    }
)
_BASH_LONG_OPTIONS_WITH_OPERANDS = frozenset({"--init-file", "--rcfile"})
_INTERPRETER_LONG_OPTIONS = {
    "ash": frozenset({"--login"}),
    "bash": _BASH_LONG_OPTIONS,
    "dash": frozenset(),
    "sh": frozenset({"--login"}),
    "zsh": frozenset(
        {
            "--emacs",
            "--interactive",
            "--login",
            "--no-global-rcs",
            "--no-rcs",
            "--restricted",
            "--verbose",
            "--xtrace",
        }
    ),
}
_INTERPRETER_LONG_OPTIONS_WITH_OPERANDS = {
    "ash": frozenset(),
    "bash": _BASH_LONG_OPTIONS_WITH_OPERANDS,
    "dash": frozenset(),
    "sh": frozenset(),
    "zsh": frozenset(),
}
_SCRIPT_ASSIGNMENT = re.compile(
    r"(?im)(?:^|[\s;&|()])(?:export\s+)?[\"']?"
    r"(?P<key>[A-Za-z_][A-Za-z0-9_]*)(?:[\"']?\s*)="
)
_KUBECONFIG_CONTENT = re.compile(r"(?is)\bapiVersion\s*:\s*v1\b.*\bclusters\s*:")
_SERVICE_ACCOUNT_PATH = "/var/run/secrets/kubernetes.io/serviceaccount"
_SCRIPT_CREDENTIAL_FLAG = re.compile(
    r"(?i)(?:\bcurl[^\n]*?(?:[ \t]+-(?:H|u)(?:[ \t]|=|\S)|"
    r"[ \t]+--(?:header|user|oauth2-bearer|proxy-header|proxy-user)(?:[ \t]|=)))|"
    r"(?:\b(?:curl|kubectl)[^\n]*?(?:[ \t]+--(?:authorization|kubeconfig|token|password|"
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


def sanitize_shell_validation_error(
    error: ValidationError,
    *,
    model_name: str,
    input_type: Literal["python", "json"] = "python",
) -> ValidationError:
    """Rebuild a shell-schema error without retaining rejected input values."""
    line_errors: list[InitErrorDetails] = []
    for detail in error.errors(include_url=False, include_input=False):
        line_error = InitErrorDetails(
            type=detail["type"],
            loc=detail["loc"],
            input=None,
        )
        if context := detail.get("ctx"):
            line_error["ctx"] = context
        line_errors.append(line_error)
    return ValidationError.from_exception_data(
        model_name,
        line_errors,
        input_type=input_type,
        hide_input=True,
    )


def _argv_contains_credentials(command: Sequence[str]) -> bool:
    try:
        executable_index = _effective_executable_index(command)
    except ValueError:
        return True
    executable = _executable_name(command, executable_index)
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
    try:
        interpreter_command = _interpreter_command(command, executable_index)
    except ValueError:
        return True
    return interpreter_command is not None and _script_contains_credentials(
        interpreter_command,
        validate_syntax=True,
    )


def _script_contains_credentials(script: str | None, *, validate_syntax: bool = False) -> bool:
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
        or (validate_syntax and _shell_text_is_malformed(script))
    )


def _effective_executable_index(command: Sequence[str]) -> int | None:
    if not command:
        return None
    index = 0
    wrapper_depth = 0
    while _executable_name(command, index) == "env":
        wrapper_depth += 1
        if wrapper_depth > _MAX_ENV_WRAPPER_DEPTH:
            raise ValueError("shell env wrapper depth exceeds the maximum")
        next_index = _env_executable_index(command, index)
        if next_index is None:
            return None
        index = next_index
    return index


def _env_executable_index(command: Sequence[str], executable_index: int) -> int | None:
    index = executable_index + 1
    while index < len(command):
        argument = command[index]
        if argument == "--":
            return _index_after_env_assignments(command, index + 1)
        if argument in {"-S", "--split-string"} or argument.startswith(("-S", "--split-string=")):
            raise ValueError("env split-string options are prohibited")
        if argument in _ENV_NO_OPERAND_OPTIONS:
            index += 1
            continue
        if argument in {"-u", "--unset"}:
            index = _index_after_env_option_operand(command, index, environment_key=True)
            continue
        if argument.startswith("-u") and argument != "-u":
            _validate_env_environment_key(argument[2:])
            index += 1
            continue
        if argument.startswith("--unset="):
            _validate_env_environment_key(argument.partition("=")[2])
            index += 1
            continue
        if argument in {"-C", "--chdir"}:
            index = _index_after_env_option_operand(command, index, environment_key=False)
            continue
        if argument.startswith("-C") and argument != "-C":
            _validate_env_attached_path(argument[2:])
            index += 1
            continue
        if argument.startswith("--chdir="):
            _validate_env_attached_path(argument.partition("=")[2])
            index += 1
            continue
        if _is_env_assignment(argument):
            return _index_after_env_assignments(command, index)
        if argument.startswith(("-", "+")):
            raise ValueError("env uses an unsupported or ambiguous option")
        return index
    return None


def _index_after_env_assignments(command: Sequence[str], start_index: int) -> int | None:
    index = start_index
    while index < len(command) and _is_env_assignment(command[index]):
        index += 1
    if index >= len(command):
        return None
    return index


def _index_after_env_option_operand(
    command: Sequence[str],
    option_index: int,
    *,
    environment_key: bool,
) -> int:
    operand_index = option_index + 1
    if operand_index >= len(command) or command[operand_index].startswith(("-", "+")):
        raise ValueError("env option requires an unambiguous operand")
    if environment_key:
        _validate_env_environment_key(command[operand_index])
    return operand_index + 1


def _validate_env_environment_key(value: str) -> None:
    if _ENVIRONMENT_KEY.fullmatch(value) is None:
        raise ValueError("env unset option requires a canonical environment key")


def _validate_env_attached_path(value: str) -> None:
    if not value:
        raise ValueError("env chdir option requires a path")


def _is_env_assignment(argument: str) -> bool:
    key, separator, _ = argument.partition("=")
    return bool(separator) and _ENVIRONMENT_KEY.fullmatch(key) is not None


def _executable_name(command: Sequence[str], index: int | None) -> str:
    if index is None:
        return ""
    return PurePath(command[index]).name.lower()


def _interpreter_command(command: Sequence[str], executable_index: int | None) -> str | None:
    executable = _executable_name(command, executable_index)
    if executable not in _SHELL_INTERPRETERS:
        return None
    if executable_index is None:
        return None
    index = executable_index + 1
    while index < len(command):
        option = command[index]
        if option == "--":
            return None
        if option.startswith("--"):
            if "=" in option:
                raise ValueError("shell interpreter long option has an ambiguous operand")
            if option in _INTERPRETER_LONG_OPTIONS_WITH_OPERANDS[executable]:
                index = _index_after_option_operand(command, index)
                continue
            if option in _INTERPRETER_LONG_OPTIONS[executable]:
                index += 1
                continue
            raise ValueError("shell interpreter uses an unsupported long option")
        if not option.startswith(("-", "+")) or option in {"-", "+"}:
            return None
        option_characters = option[1:]
        # `sh` may resolve to Bash, so treat Bash's `O` conservatively for every
        # supported interpreter instead of trusting the argv basename.
        operand_options = {"o", "O"}
        operand_positions = [
            position
            for position, character in enumerate(option_characters)
            if character in operand_options
        ]
        if operand_positions:
            if (
                len(operand_positions) != 1
                or operand_positions[0] != len(option_characters) - 1
                or "c" in option_characters
            ):
                raise ValueError("shell interpreter short option bundle is ambiguous")
            index = _index_after_option_operand(command, index)
            continue
        if option.startswith("-") and "c" in option_characters:
            command_index = index + 1
            if command_index >= len(command):
                raise ValueError("shell interpreter command option requires command text")
            return command[command_index]
        index += 1
    return None


def _index_after_option_operand(command: Sequence[str], option_index: int) -> int:
    operand_index = option_index + 1
    if operand_index >= len(command) or command[operand_index].startswith(("-", "+")):
        raise ValueError("shell interpreter option requires an unambiguous operand")
    return operand_index + 1


def _shell_text_is_malformed(script: str) -> bool:
    try:
        lexer = shlex.shlex(script, posix=True, punctuation_chars="();<>|&")
        lexer.commenters = "#"
        lexer.whitespace_split = True
        list(lexer)
    except ValueError:
        return True
    return False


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
