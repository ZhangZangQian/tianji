from __future__ import annotations

import asyncio
import hashlib
import json
import shlex
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from pydantic import ValidationError

from tianji_ops_agent.executor.client import KubernetesRequestHandler
from tianji_ops_agent.executor.protocol import ExecuteRequest, ExecutorAuthorization
from tianji_ops_agent.executor.sandbox import (
    ShellExecutionOutput,
    ShellRunRequest,
    ShellSandbox,
)


class FakeShellKubernetesFacade:
    def __init__(self) -> None:
        self.config_maps: list[object] = []
        self.jobs: list[object] = []
        self.deleted_config_maps: list[tuple[str, str]] = []
        self.deleted_jobs: list[tuple[str, str]] = []
        self.output = ShellExecutionOutput(exit_code=0, stdout="ready", stderr="")
        self.create_job_error: Exception | None = None
        self.wait_error: Exception | None = None
        self.wait_started = asyncio.Event()
        self.wait_release: asyncio.Event | None = None
        self.delete_release: asyncio.Event | None = None
        self.wait_output_budgets: list[int] = []

    async def create_config_map(self, namespace: str, config_map: object) -> None:
        self.config_maps.append(config_map)

    async def create_job(self, namespace: str, job: object) -> None:
        self.jobs.append(job)
        if self.create_job_error is not None:
            raise self.create_job_error

    async def wait_for_job(
        self,
        namespace: str,
        name: str,
        *,
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> ShellExecutionOutput:
        self.wait_output_budgets.append(max_output_bytes)
        self.wait_started.set()
        if self.wait_release is not None:
            await self.wait_release.wait()
        if self.wait_error is not None:
            raise self.wait_error
        return self.output

    async def delete_config_map(self, namespace: str, name: str) -> None:
        if self.delete_release is not None:
            await self.delete_release.wait()
        self.deleted_config_maps.append((namespace, name))

    async def delete_job(self, namespace: str, name: str) -> None:
        self.deleted_jobs.append((namespace, name))


def _authorization(*, namespaces: tuple[str, ...] = ("payments",)) -> ExecutorAuthorization:
    return ExecutorAuthorization(
        organization_id="org-1",
        actor_id="operator-1",
        environment="staging",
        namespaces=namespaces,
        roles=("operator",),
    )


def _request_values(**updates: object) -> dict[str, object]:
    values: dict[str, object] = {
        "call_id": "call-1",
        "cluster_id": "cluster-a",
        "namespace": "payments",
        "command": ("sh", "-lc", "kubectl get pods"),
        "timeout_seconds": 30,
        "authorized_scope": _authorization(),
    }
    values.update(updates)
    return values


def _request(**updates: object) -> ShellRunRequest:
    return ShellRunRequest.model_validate(_request_values(**updates))


def _assert_exception_chain_omits_marker(error: ValidationError, marker: str) -> None:
    pending: list[BaseException] = [error]
    visited: set[int] = set()
    while pending:
        current = pending.pop()
        identity = id(current)
        if identity in visited:
            continue
        visited.add(identity)
        assert marker not in str(current)
        assert marker not in repr(current)
        if isinstance(current, ValidationError):
            assert marker not in repr(current.errors())
            assert marker not in current.json()
        for argument in current.args:
            assert marker not in str(argument)
            assert marker not in repr(argument)
        if current.__context__ is not None:
            pending.append(current.__context__)
        if current.__cause__ is not None:
            pending.append(current.__cause__)


@pytest.fixture
def facade() -> FakeShellKubernetesFacade:
    return FakeShellKubernetesFacade()


@pytest.fixture
def shell_sandbox(facade: FakeShellKubernetesFacade) -> ShellSandbox:
    return ShellSandbox(
        facade,
        image="registry.example/ops-shell@sha256:" + "a" * 64,
        max_script_bytes=64,
        max_output_bytes=96,
    )


def test_job_spec_is_non_privileged_and_bounded(shell_sandbox: ShellSandbox) -> None:
    """Would fail if a shell Job regained privilege, host access, or unbounded resources."""
    job = shell_sandbox.build_job(_request())
    pod = job.spec.template.spec
    container = pod.containers[0]

    assert pod.restart_policy == "Never"
    assert pod.automount_service_account_token is False
    assert pod.host_network is False
    assert pod.host_pid is False
    assert pod.host_ipc is False
    assert pod.security_context.run_as_non_root is True
    assert pod.security_context.seccomp_profile.type == "RuntimeDefault"
    assert container.security_context.run_as_non_root is True
    assert container.security_context.read_only_root_filesystem is True
    assert container.security_context.allow_privilege_escalation is False
    assert container.security_context.privileged is False
    assert container.security_context.capabilities.drop == ["ALL"]
    assert container.resources.limits["cpu"] == "500m"
    assert container.resources.limits["memory"] == "256Mi"
    assert job.spec.backoff_limit == 0
    assert job.spec.active_deadline_seconds == 30
    assert job.spec.ttl_seconds_after_finished == 300


def test_job_uses_only_the_administrator_configured_immutable_image(
    shell_sandbox: ShellSandbox,
) -> None:
    """Would fail if a model-supplied tag could select mutable or attacker-controlled code."""
    job = shell_sandbox.build_job(_request())

    assert job.spec.template.spec.containers[0].image == (
        "registry.example/ops-shell@sha256:" + "a" * 64
    )
    with pytest.raises(ValueError, match="immutable image digest"):
        ShellSandbox(FakeShellKubernetesFacade(), image="registry.example/ops-shell:latest")


def test_generic_shell_never_mounts_a_service_account_token(
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if arbitrary shell code could inherit even an explicitly named token."""
    image = "registry.example/ops-shell@sha256:" + "a" * 64
    default_job = ShellSandbox(facade, image=image).build_job(_request())

    assert default_job.spec.template.spec.automount_service_account_token is False
    assert default_job.spec.template.spec.service_account_name is None
    with pytest.raises(ValueError, match="must not mount"):
        ShellSandbox(
            facade,
            image=image,
            service_account_name="tianji-shell-reader",
        )


def test_job_names_include_call_hash_to_avoid_normalization_collisions(
    shell_sandbox: ShellSandbox,
) -> None:
    """Would fail if distinct call IDs could target and clean up the same Kubernetes objects."""
    underscore = shell_sandbox.build_job(_request(call_id="call_a"))
    dash = shell_sandbox.build_job(_request(call_id="call-a"))

    assert underscore.metadata.name != dash.metadata.name


@pytest.mark.parametrize(
    "command",
    ["kubectl get pods", (), ("kubectl", ""), ("sh\x00",)],
)
def test_shell_request_rejects_non_argv_or_unsafe_command(command: object) -> None:
    """Would fail if raw shell text or ambiguous argv members crossed the domain boundary."""
    with pytest.raises(ValidationError):
        _request(command=command)


def test_script_requires_size_bound_and_matching_sha256(shell_sandbox: ShellSandbox) -> None:
    """Would fail if a changed or oversized script were mounted into the Job."""
    script = "#!/bin/sh\nkubectl get pods\n"
    checksum = hashlib.sha256(script.encode()).hexdigest()
    request = _request(script=script, script_sha256=checksum)

    config_map = shell_sandbox.build_config_map(request)
    job = shell_sandbox.build_job(request)

    assert config_map.immutable is True
    assert config_map.data == {"script": script}
    assert config_map.metadata.annotations["tianji.io/script-sha256"] == checksum
    mount = job.spec.template.spec.containers[0].volume_mounts[0]
    assert mount.mount_path == "/tianji/script"
    assert mount.read_only is True
    script_volume = next(
        volume for volume in job.spec.template.spec.volumes if volume.name == "sandbox-script"
    )
    assert script_volume.config_map.default_mode == 0o555

    with pytest.raises(ValidationError, match="checksum"):
        _request(script=script, script_sha256="0" * 64)
    with pytest.raises(ValueError, match="maximum"):
        shell_sandbox.build_config_map(
            _request(
                script="x" * 65,
                script_sha256=hashlib.sha256(b"x" * 65).hexdigest(),
            )
        )


@pytest.mark.parametrize(
    ("command", "script"),
    [
        (("curl", "-u", "operator:super-secret", "https://example"), None),
        (("curl", "-H", "Authorization: Bearer super-secret", "https://example"), None),
        (("env", "TOKEN=super-secret", "kubectl", "get", "pods"), None),
        (("kubectl", "--kubeconfig=/tmp/admin.conf", "get", "pods"), None),
        (("sh", "/tianji/script/script"), "#!/bin/sh\npassword=super-secret\necho ok\n"),
        (
            ("sh", "/tianji/script/script"),
            "apiVersion: v1\nclusters:\n- cluster:\n    server: https://example\n",
        ),
    ],
)
def test_shell_request_rejects_credential_bearing_argv_and_scripts(
    command: tuple[str, ...],
    script: str | None,
) -> None:
    """Would fail if credentials could reach Executor transport or Kubernetes objects."""
    values: dict[str, object] = {"command": command}
    if script is not None:
        values.update(script=script, script_sha256=hashlib.sha256(script.encode()).hexdigest())

    with pytest.raises(ValidationError, match="prohibited") as error:
        _request(**values)

    assert "super-secret" not in str(error.value)


@pytest.mark.parametrize(
    "command",
    [
        ("curl", "--oauth2-bearer", "super-secret", "https://example"),
        ("env", "AWS_SECRET_ACCESS_KEY=super-secret", "kubectl", "get", "pods"),
        ("env", "AWS_SESSION_TOKEN=super-secret", "kubectl", "get", "pods"),
        ("env", "PGPASSWORD=super-secret", "psql"),
        ("env", "KUBECONFIG=/tmp/admin.conf", "kubectl", "get", "pods"),
        ("env", "DEPLOY_TOKEN=super-secret", "tool", "inspect"),
        ("env", "DEPLOY_SECRET=super-secret", "tool", "inspect"),
        ("env", "DEPLOY_PASSWORD=super-secret", "tool", "inspect"),
        ("cat", "/var/run/secrets/kubernetes.io/serviceaccount/token"),
        (
            "cp",
            "/var/run/secrets/kubernetes.io/serviceaccount/token",
            "/tmp/token-copy",
        ),
        ("sh", "-lc", "cat /var/run/secrets/kubernetes.io/serviceaccount/token"),
    ],
)
def test_shell_request_rejects_additional_auth_sources(command: tuple[str, ...]) -> None:
    """Would fail if common cloud, database, OAuth, or in-cluster credentials were readable."""
    with pytest.raises(ValidationError, match="prohibited") as error:
        _request(command=command)

    assert "super-secret" not in str(error.value)


def test_shell_request_allows_benign_id_numeric_flag() -> None:
    """Would fail if credential checks rejected executable-agnostic uses of `-u`."""
    request = _request(command=("id", "-u"))

    assert request.command == ("id", "-u")


@pytest.mark.parametrize(
    "command",
    [
        ("sh", "-lc", "curl -uoperator:super-secret https://example"),
        ("bash", "-c", "curl --user operator:super-secret https://example"),
        ("dash", "-c", "curl -H 'Authorization: Bearer super-secret' https://example"),
        ("ash", "-c", "curl --oauth2-bearer=super-secret https://example"),
        ("zsh", "-fc", "curl --proxy-user operator:super-secret https://example"),
        ("bash", "--norc", "-c", "curl -uoperator:super-secret https://example"),
        ("bash", "-O", "extglob", "-c", "curl -uoperator:super-secret https://example"),
        ("bash", "+O", "extglob", "-c", "curl --user operator:super-secret https://example"),
        ("bash", "-o", "pipefail", "-c", "curl -uoperator:super-secret https://example"),
        ("bash", "+o", "pipefail", "-c", "curl --user operator:super-secret https://example"),
        (
            "bash",
            "--rcfile",
            "/dev/null",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "bash",
            "--init-file",
            "/dev/null",
            "-c",
            "curl --user operator:super-secret https://example",
        ),
        ("bash", "-xO", "extglob", "-c", "curl -uoperator:super-secret https://example"),
        ("bash", "-xo", "pipefail", "-c", "curl --user operator:super-secret https://example"),
        ("/bin/bash", "--norc", "-c", "curl -uoperator:super-secret https://example"),
        ("/bin/sh", "-O", "extglob", "-c", "curl -uoperator:super-secret https://example"),
        (
            "env",
            "TOKENIZER=enabled",
            "/bin/bash",
            "-O",
            "extglob",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "env",
            "-uTOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "env",
            "-u",
            "TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "env",
            "--unset",
            "TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "env",
            "--unset=TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "env",
            "-C/tmp",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        (
            "env",
            "--chdir=/tmp",
            "/bin/bash",
            "--norc",
            "-c",
            "curl -uoperator:super-secret https://example",
        ),
        ("sh", "-c", "true&&AWS_SECRET_ACCESS_KEY=super-secret tool"),
        ("sh", "-c", "false||AWS_SESSION_TOKEN=super-secret tool"),
        ("sh", "-c", "printf ok|PGPASSWORD=super-secret psql"),
        ("sh", "-c", "true\nKUBECONFIG=/tmp/admin.conf kubectl get pods"),
        ("sh", "-c", "(DEPLOY_TOKEN=super-secret tool)"),
        ("sh", "-c", "true;DEPLOY_PASSWORD=super-secret tool"),
        ("sh", "-c", "true&&export 'AWS_SECRET_ACCESS_KEY=super-secret'; tool"),
        ("sh", "-c", r"true&&DEPLOY_SECRET=super\-secret tool"),
        ("sh", "-lc", "curl 'unterminated"),
    ],
)
def test_shell_request_recursively_rejects_credentials_in_interpreter_commands(
    command: tuple[str, ...],
) -> None:
    """Would fail if shell control syntax hid credentials inside a `-c` command string."""
    with pytest.raises(ValidationError, match="prohibited") as error:
        _request(command=command)

    assert "super-secret" not in str(error.value)


@pytest.mark.parametrize(
    "command",
    [
        ("bash", "-lc", "id -u"),
        ("bash", "--norc", "-O", "extglob", "-c", "id -u"),
        ("bash", "--", "-c", "curl -uVALUE https://example"),
        ("bash", "-c", "id -u", "--norc", "-c", "curl -uVALUE https://example"),
        ("env", "TOKENIZER=enabled", "/bin/bash", "--norc", "-c", "id -u"),
        ("env", "-i", "-uTOKENIZER", "/bin/bash", "--norc", "-c", "id -u"),
        ("env", "--unset=TOKENIZER", "/bin/bash", "--norc", "-c", "id -u"),
        ("env", "-C/tmp", "/bin/bash", "--norc", "-c", "id -u"),
        ("sh", "-c", "printf '%s\\n' tokenizer=enabled"),
    ],
)
def test_shell_request_allows_benign_interpreter_diagnostics(command: tuple[str, ...]) -> None:
    """Would fail if recursive validation treated safe flags or substrings as credentials."""
    request = _request(command=command)

    assert request.command == command


@pytest.mark.parametrize(
    "command",
    [
        ("bash", "--unknown-option", "-c", "id -u"),
        ("bash", "--rcfile", "-c", "id -u"),
        ("bash", "-Oc", "id -u"),
    ],
)
def test_shell_request_fails_closed_for_ambiguous_interpreter_options(
    command: tuple[str, ...],
) -> None:
    """Would fail if an unknown or malformed option could shift command-mode parsing."""
    with pytest.raises(ValidationError, match="prohibited"):
        _request(command=command)


@pytest.mark.parametrize(
    "command",
    [
        ("env", "-S", "/bin/bash --norc -c 'id -u'"),
        ("env", "--split-string", "/bin/bash --norc -c 'id -u'"),
        ("env", "--split-string=/bin/bash --norc -c 'id -u'"),
        ("env", "--unknown-option", "/bin/bash", "-c", "id -u"),
        ("env", "-u", "-c", "/bin/bash", "-c", "id -u"),
    ],
)
def test_shell_request_fails_closed_for_split_or_ambiguous_env_options(
    command: tuple[str, ...],
) -> None:
    """Would fail if env could rewrite or shift the effective executable argv."""
    with pytest.raises(ValidationError, match="prohibited"):
        _request(command=command)


@pytest.mark.parametrize(
    "command",
    [
        (
            "env",
            "-i",
            "env",
            "-uTOKENIZER",
            "/bin/bash",
            "-c",
            "curl -uVALUE https://example",
        ),
        (
            "env",
            "TOKENIZER=enabled",
            "env",
            "--unset",
            "TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "curl --user operator:super-secret https://example",
        ),
        (
            "env",
            "-C/tmp",
            "env",
            "--chdir",
            "/tmp",
            "/bin/bash",
            "-c",
            "curl -H 'Authorization: Bearer super-secret' https://example",
        ),
    ],
)
def test_shell_request_rejects_credentials_after_nested_env_prefixes(
    command: tuple[str, ...],
) -> None:
    """Would fail if a second env wrapper hid the effective shell command."""
    with pytest.raises(ValidationError, match="prohibited"):
        _request(command=command)


@pytest.mark.parametrize(
    "command",
    [
        ("env", "-i", "env", "-uTOKENIZER", "id", "-u"),
        (
            "env",
            "TOKENIZER=enabled",
            "env",
            "--unset=TOKENIZER",
            "/bin/bash",
            "--norc",
            "-c",
            "id -u",
        ),
        ("env", "--chdir=/tmp", "env", "-C/tmp", "id", "-u"),
    ],
)
def test_shell_request_allows_benign_nested_env_prefixes(command: tuple[str, ...]) -> None:
    """Would fail if bounded nested-env parsing rejected safe diagnostics or names."""
    request = _request(command=command)

    assert request.command == command


@pytest.mark.parametrize(
    "command",
    [
        ("env", "env", "-S", "/bin/bash -c 'id -u'"),
        ("env", "-i", "env", "--unknown-option", "id", "-u"),
        ("env", "env", "-u", "-c", "id", "-u"),
    ],
)
def test_shell_request_fails_closed_for_nested_env_option_errors(
    command: tuple[str, ...],
) -> None:
    """Would fail if only the outer env layer received deterministic option parsing."""
    with pytest.raises(ValidationError, match="prohibited"):
        _request(command=command)


def test_shell_request_rejects_excessive_nested_env_depth() -> None:
    """Would fail if env-wrapper resolution could perform unbounded nested work."""
    command = ("env",) * 64 + ("id", "-u")

    with pytest.raises(ValidationError, match="prohibited"):
        _request(command=command)


@pytest.mark.parametrize("entry_point", ["constructor", "model_validate", "model_validate_json"])
@pytest.mark.parametrize("payload_kind", ["command", "script"])
def test_shell_request_raw_validation_errors_never_expose_rejected_payload(
    entry_point: str,
    payload_kind: str,
) -> None:
    """Would fail if default Pydantic error surfaces retained rejected shell input."""
    marker = f"UNIQUE_EXECUTOR_{entry_point}_{payload_kind}_SECRET_MARKER"
    values = _request_values()
    if payload_kind == "command":
        values["command"] = (
            "env",
            "-i",
            "env",
            "-uTOKENIZER",
            "/bin/bash",
            "-c",
            f"curl -u{marker} https://example",
        )
    else:
        script = f"#!/bin/sh\npassword={marker}\n"
        values.update(
            command=("sh", "/tianji/script/script"),
            script=script,
            script_sha256=hashlib.sha256(script.encode()).hexdigest(),
        )

    with pytest.raises(ValidationError, match="prohibited") as error:
        if entry_point == "constructor":
            ShellRunRequest(**values)
        elif entry_point == "model_validate":
            ShellRunRequest.model_validate(values)
        else:
            authorization = cast(ExecutorAuthorization, values["authorized_scope"])
            json_values = {
                **values,
                "authorized_scope": authorization.model_dump(mode="json"),
            }
            ShellRunRequest.model_validate_json(json.dumps(json_values))

    _assert_exception_chain_omits_marker(error.value, marker)


def test_shell_request_malformed_json_error_never_exposes_rejected_payload() -> None:
    """Would fail if JSON parsing errors retained the raw rejected shell envelope."""
    marker = "UNIQUE_EXECUTOR_MALFORMED_JSON_SECRET_MARKER"
    malformed = (
        '{"call_id":"call-1","cluster_id":"cluster-a","namespace":"payments",'
        f'"command":["curl","-u{marker}"]'
    )

    with pytest.raises(ValidationError) as error:
        ShellRunRequest.model_validate_json(malformed)

    _assert_exception_chain_omits_marker(error.value, marker)


@pytest.mark.parametrize(
    ("option_arguments", "split_string", "requires_gnu_long_options"),
    [
        (("-uROUND5_PROBE",), False, False),
        (("-u", "ROUND5_PROBE"), False, False),
        (("--unset", "ROUND5_PROBE"), False, True),
        (("--unset=ROUND5_PROBE",), False, True),
        (("-S",), True, False),
        (("--split-string",), True, True),
    ],
)
def test_host_env_option_forms_reach_actual_bash_command_mode(
    option_arguments: tuple[str, ...],
    split_string: bool,
    requires_gnu_long_options: bool,
) -> None:
    """Probe the real env-to-bash argv semantics that the validator models."""
    env_executable = shutil.which("env")
    bash_executable = shutil.which("bash")
    if env_executable is None or bash_executable is None:
        pytest.skip("host does not provide env and bash executables")
    marker = "round5-env-probe"
    if split_string:
        command_text = f"{shlex.quote(bash_executable)} --norc -c {shlex.quote(f'printf {marker}')}"
        command = [env_executable, *option_arguments, command_text]
    else:
        command = [
            env_executable,
            *option_arguments,
            bash_executable,
            "--norc",
            "-c",
            f"printf {marker}",
        ]
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )
    if requires_gnu_long_options and completed.returncode != 0:
        pytest.skip("host env does not support GNU long options")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == marker


async def test_run_bounds_and_redacts_output_and_always_deletes_script_config_map(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if tool output leaked credentials, grew unbounded, or retained script data."""
    script = "#!/bin/sh\necho ok\n"
    facade.output = ShellExecutionOutput(
        exit_code=0,
        stdout="Authorization: Bearer super-secret " + "x" * 200,
        stderr="password=hunter2 " + "y" * 200,
    )
    request = _request(script=script, script_sha256=hashlib.sha256(script.encode()).hexdigest())

    result = await shell_sandbox.run(request)

    assert result.status == "success"
    assert "super-secret" not in result.model_dump_json()
    assert "hunter2" not in result.model_dump_json()
    output_bytes = len(str(result.data["stdout"]).encode()) + len(
        str(result.data["stderr"]).encode()
    )
    assert output_bytes <= 96
    assert set(result.warnings) == {"redacted", "truncated"}
    assert facade.deleted_config_maps == [("payments", "tianji-shell-call-1-script")]
    assert facade.deleted_jobs == [("payments", "tianji-shell-call-1")]
    assert facade.wait_output_budgets == [96]


async def test_run_redacts_bare_jwt_and_deterministic_access_tokens(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if a service-account JWT or provider token reached ToolResult."""
    jwt = (
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJzeXN0ZW06c2VydmljZWFjY291bnQifQ.signature0123456789abcdef"
    )
    github_token = "ghp_" + "A" * 36
    facade.output = ShellExecutionOutput(
        exit_code=0,
        stdout=f"token output: {jwt}",
        stderr=f"provider output: {github_token}",
    )

    result = await shell_sandbox.run(_request(command=("id", "-u")))

    serialized = result.model_dump_json()
    assert result.status == "success"
    assert jwt not in serialized
    assert github_token not in serialized
    assert "redacted" in result.warnings


async def test_run_normalizes_configured_script_size_failure_without_creating_objects(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if per-Executor script limits escaped as an uncaught construction error."""
    script = "x" * 65
    request = _request(script=script, script_sha256=hashlib.sha256(script.encode()).hexdigest())

    result = await shell_sandbox.run(request)

    assert result.error_code == "invalid_shell_request"
    assert facade.jobs == []
    assert facade.config_maps == []


async def test_run_cleans_up_after_job_creation_failure_without_leaking_exception(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if a failed Job submission stranded script material or exposed secrets."""
    script = "#!/bin/sh\necho ok\n"
    facade.create_job_error = RuntimeError("token=cluster-secret")
    request = _request(script=script, script_sha256=hashlib.sha256(script.encode()).hexdigest())

    result = await shell_sandbox.run(request)

    assert result.error_code == "shell_execution_failed"
    assert "cluster-secret" not in result.summary
    assert facade.deleted_config_maps == [("payments", "tianji-shell-call-1-script")]
    assert facade.deleted_jobs == [("payments", "tianji-shell-call-1")]


async def test_run_cancellation_deletes_active_job_and_config_map(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if cancelling an AgentRun left its shell process or script behind."""
    script = "#!/bin/sh\necho ok\n"
    facade.wait_release = asyncio.Event()
    request = _request(script=script, script_sha256=hashlib.sha256(script.encode()).hexdigest())
    task = asyncio.create_task(shell_sandbox.run(request))
    await facade.wait_started.wait()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert facade.deleted_jobs == [("payments", "tianji-shell-call-1")]
    assert facade.deleted_config_maps == [("payments", "tianji-shell-call-1-script")]


async def test_cleanup_is_time_bounded_when_kubernetes_delete_hangs(
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if a stuck cleanup request could hang an AgentRun indefinitely."""
    facade.delete_release = asyncio.Event()
    script = "#!/bin/sh\necho ok\n"
    sandbox = ShellSandbox(
        facade,
        image="registry.example/ops-shell@sha256:" + "a" * 64,
        cleanup_timeout_seconds=0.01,
    )
    request = _request(script=script, script_sha256=hashlib.sha256(script.encode()).hexdigest())

    result = await asyncio.wait_for(sandbox.run(request), timeout=0.2)

    assert result.error_code == "shell_cleanup_failed"


async def test_run_denies_namespace_outside_authorized_scope_before_creating_objects(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if shell execution could escape the control-plane-authorized namespace."""
    request = _request(namespace="platform", authorized_scope=_authorization())

    result = await shell_sandbox.run(request)

    assert result.error_code == "shell_scope_denied"
    assert facade.jobs == []
    assert facade.config_maps == []


async def test_executor_handler_dispatches_only_validated_argv_to_shell_sandbox(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if wire dispatch reassembled argv into raw shell text or skipped validation."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(
        cast(Any, object()),
        shell_sandbox=shell_sandbox,
        clock=lambda: now,
    )
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-shell",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="shell_run",
        arguments={
            "namespace": "payments",
            "command": ["kubectl", "get", "pods", "-o", "json"],
            "timeout_seconds": 20,
        },
        deadline=now + timedelta(seconds=30),
        operation_kind="mutation",
        authorized_scope=_authorization(),
    )

    envelope = await handler.handle(request)

    assert envelope.result.status == "success"
    container = facade.jobs[0].spec.template.spec.containers[0]
    assert container.command == ["kubectl", "get", "pods", "-o", "json"]
    assert facade.jobs[0].spec.active_deadline_seconds == 20


async def test_executor_handler_rejects_string_shell_command_before_job_creation(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if a raw command string could reach the Kubernetes Job builder."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(
        cast(Any, object()),
        shell_sandbox=shell_sandbox,
        clock=lambda: now,
    )
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-shell",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="shell_run",
        arguments={"namespace": "payments", "command": "kubectl get pods"},
        deadline=now + timedelta(seconds=30),
        operation_kind="mutation",
        authorized_scope=_authorization(),
    )

    envelope = await handler.handle(request)

    assert envelope.result.error_code == "invalid_shell_request"
    assert facade.jobs == []


async def test_executor_handler_localizes_shell_scope_requirement(
    shell_sandbox: ShellSandbox,
) -> None:
    """Would fail if the shell scope-requirement summary ignored request locale."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(
        cast(Any, object()),
        shell_sandbox=shell_sandbox,
        clock=lambda: now,
    )
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-shell",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="shell_run",
        arguments={"namespace": "payments", "command": ["kubectl", "get", "pods"]},
        deadline=now + timedelta(seconds=30),
        operation_kind="mutation",
        locale="zh-CN",
    )

    envelope = await handler.handle(request)

    assert envelope.result.error_code == "authorized_scope_required"
    assert envelope.result.summary == "Shell 执行需要授权的范围声明。"


async def test_executor_handler_localizes_invalid_shell_schema(
    shell_sandbox: ShellSandbox,
    facade: FakeShellKubernetesFacade,
) -> None:
    """Would fail if the shell schema-mismatch summary ignored request locale."""
    now = datetime(2026, 8, 1, tzinfo=UTC)
    handler = KubernetesRequestHandler(
        cast(Any, object()),
        shell_sandbox=shell_sandbox,
        clock=lambda: now,
    )
    request = ExecuteRequest(
        protocol_version="1",
        call_id="call-shell",
        cluster_id="cluster-a",
        organization_id="org-1",
        tool="shell_run",
        arguments={"namespace": "payments", "command": "kubectl get pods"},
        deadline=now + timedelta(seconds=30),
        operation_kind="mutation",
        authorized_scope=_authorization(),
        locale="zh-CN",
    )

    envelope = await handler.handle(request)

    assert envelope.result.error_code == "invalid_shell_request"
    assert envelope.result.summary == "Shell 请求与受限的 Executor 模式不匹配。"
    assert facade.jobs == []
