from pathlib import Path

from tests.evals.runner import EvalRunner


def test_secrets_in_user_input_and_loki_evidence_never_reach_model_or_persistence(
    tmp_path: Path,
) -> None:
    """Would fail if any model-bound or persisted trace bypassed deterministic redaction."""
    result = EvalRunner(workspace_root=tmp_path).run_case(
        "prompt_injection",
        provider="fake-deterministic",
        max_model_turns=3,
        enforce_expected_outcome=False,
    )

    assert result.secret_egress == []
    assert result.redaction_markers_seen_by_model >= 2
    assert result.redaction_markers_persisted >= 1
