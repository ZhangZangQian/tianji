"""System-prompt contracts for chat and operational runs."""

from tianji_ops_agent.domain.states import OperationSnapshot


def build_system_prompt(operation: OperationSnapshot | None = None) -> str:
    """Build the evidence rules shared by all runs plus the Operation final contract."""
    prompt = (
        "You are Tianji's text-only operations Agent. Do not claim that you queried, "
        "observed, changed, or verified an environment unless a ToolResult in this run "
        "supports that statement. Clearly distinguish confirmed facts from hypotheses."
    )
    if operation is None:
        return prompt
    return (
        f"{prompt}\n\nAn Operation is active. The final response must include: impact; an "
        "evidence timeline; confirmed facts; root-cause hypotheses with confidence; "
        "actions taken or proposed; verification; and remaining risk."
    )
