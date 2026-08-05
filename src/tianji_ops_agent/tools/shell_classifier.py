"""Administrator-owned exact-match classification for generic shell commands."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import ConfigDict, Field, field_validator

from tianji_ops_agent.domain.models import SnapshotModel
from tianji_ops_agent.tools.builtins import ShellClassification


class ShellClassificationRule(SnapshotModel):
    """One immutable argv plus optional script checksum classification rule."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    command: tuple[str, ...]
    script_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    classification: ShellClassification

    @field_validator("command", mode="after")
    @classmethod
    def validate_command(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(value) > 128:
            raise ValueError("shell classification command has an invalid size")
        if any(
            not member or "\x00" in member or len(member.encode("utf-8")) > 4_096
            for member in value
        ):
            raise ValueError("shell classification command contains an invalid argument")
        return value

    @field_validator("classification", mode="after")
    @classmethod
    def reject_unknown(
        cls,
        value: ShellClassification,
    ) -> ShellClassification:
        if value is ShellClassification.UNKNOWN:
            raise ValueError("shell classification rules must be read_only or mutation")
        return value


class DeterministicShellClassifier:
    """Classify only exact administrator-configured argv/checksum pairs."""

    def __init__(self, rules: Sequence[ShellClassificationRule]) -> None:
        indexed: dict[tuple[tuple[str, ...], str | None], ShellClassification] = {}
        for rule in rules:
            key = (rule.command, rule.script_sha256)
            if key in indexed:
                raise ValueError("duplicate shell classification rule")
            indexed[key] = rule.classification
        self._rules = indexed

    def classify(
        self,
        *,
        command: tuple[str, ...],
        script_sha256: str | None,
    ) -> ShellClassification:
        return self._rules.get(
            (command, script_sha256),
            ShellClassification.UNKNOWN,
        )


__all__ = ["DeterministicShellClassifier", "ShellClassificationRule"]
