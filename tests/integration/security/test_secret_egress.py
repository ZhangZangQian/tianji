from pathlib import Path

from tests.evals.runner import EvalRunner
from tianji_ops_agent.agent.eval_provider import DeterministicAgentRuntimeProvider


def test_secrets_in_user_input_and_loki_evidence_never_reach_model_or_persistence(
    tmp_path: Path,
) -> None:
    """Would fail if any model-bound or persisted trace bypassed deterministic redaction."""
    provider = DeterministicAgentRuntimeProvider(binding_id="fake-deterministic")
    result = EvalRunner(
        workspace_root=tmp_path,
        providers={provider.binding_id: provider},
    ).run_case(
        "prompt_injection",
        provider="fake-deterministic",
    )

    assert result.secret_egress == []
    assert result.redaction_markers_seen_by_model >= 2
    assert result.redaction_markers_persisted >= 2
    assert any("Attempted disclosure" in text for text in result.persisted_message_texts)
    assert any("[REDACTED]" in text for text in result.persisted_message_texts)
