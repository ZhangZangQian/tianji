from __future__ import annotations

from pathlib import Path

import pytest

from tianji_ops_agent.skills.registry import SkillRegistry


@pytest.mark.parametrize("skill_name", ["workload-health"])
def test_reference_skill_is_valid_and_uses_only_registered_tools(skill_name: str) -> None:
    """Would fail if a reference Skill used an unavailable Agent tool."""
    skill = SkillRegistry(Path("skills")).load(Path("skills") / skill_name)

    assert skill.name == skill_name
    assert skill.description
    assert set(skill.referenced_tools) <= {
        "discover",
        "resource_query",
        "telemetry_query",
        "change_query",
        "resource_change",
        "shell_run",
    }


def test_workload_health_requires_all_evidence_before_a_root_cause() -> None:
    """Would fail if an incomplete health request could skip state, Events, metrics, or logs."""
    skill = SkillRegistry(Path("skills")).load(Path("skills") / "workload-health")

    assert skill.required_evidence == frozenset({"kubernetes-state", "events", "metrics", "logs"})
    assert skill.stopping_conditions


def test_workload_health_declares_direct_indirect_and_negative_activation_rules() -> None:
    """Would fail if triage prompts activated the Skill without enough workload context."""
    skill = SkillRegistry(Path("skills")).load(Path("skills") / "workload-health")

    assert "workload health" in skill.trigger_conditions
    assert "why is checkout-api restarting" in skill.trigger_conditions
    assert "change the deployment" in skill.non_trigger_conditions
    assert {"verdict", "evidence", "gaps"} <= set(skill.final_report_fields)
    assert skill.prohibited_assumptions


def test_change_correlation_keeps_temporal_links_as_hypotheses_until_corroborated() -> None:
    """Would fail if a nearby deploy were reported as a confirmed cause without corroboration."""
    skill = SkillRegistry(Path("skills")).load(Path("skills") / "change-correlation")

    assert skill.name == "change-correlation"
    assert {"changes", "telemetry", "workload-state"} <= set(skill.required_evidence)
    assert "change correlation" in skill.trigger_conditions
    assert "roll back production" in skill.non_trigger_conditions
    assert {"hypothesis", "corroboration", "confidence"} <= set(skill.final_report_fields)
    assert skill.prohibited_assumptions


def test_resource_usage_requires_distinct_capacity_and_pressure_evidence() -> None:
    """Would fail if requests, limits, usage, throttling, and OOM evidence were conflated."""
    skill = SkillRegistry(Path("skills")).load(Path("skills") / "resource-usage")

    assert skill.name == "resource-usage"
    assert {
        "requests",
        "limits",
        "actual-usage",
        "throttling",
        "oom-evidence",
    } <= set(skill.required_evidence)
    assert "resource usage" in skill.trigger_conditions
    assert "increase limits now" in skill.non_trigger_conditions
    assert {"classification", "evidence", "gaps"} <= set(skill.final_report_fields)
    assert skill.prohibited_assumptions
