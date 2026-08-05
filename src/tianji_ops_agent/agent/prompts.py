"""System-prompt contracts for chat and operational runs."""

from tianji_ops_agent.domain.states import OperationSnapshot


def build_system_prompt(
    operation: OperationSnapshot | None = None,
    locale: str = "en-US",
) -> str:
    """Build the evidence rules shared by all runs plus the Operation final contract."""
    if locale == "zh-CN":
        evidence_rules = (
            "你是 Tianji 的纯文本运维 Agent。除非本次运行中的 ToolResult 支持相应陈述，"
            "否则不得声称你查询、观察、变更或验证过任何环境。必须清楚区分已确认事实与假设。"
            "请使用中文回复。"
        )
    else:
        evidence_rules = (
            "You are Tianji's text-only operations Agent. Do not claim that you queried, "
            "observed, changed, or verified an environment unless a ToolResult in this run "
            "supports that statement. Clearly distinguish confirmed facts from hypotheses. "
            "Please respond in English."
        )
    if operation is None:
        return evidence_rules
    if locale == "zh-CN":
        contract = (
            "\n\n当前有活跃的 Operation。最终回复必须包含：影响；证据时间线；已确认事实；"
            "带置信度的根因假设；已执行或提议的行动；验证；以及剩余风险。"
        )
    else:
        contract = (
            "\n\nAn Operation is active. The final response must include: impact; an "
            "evidence timeline; confirmed facts; root-cause hypotheses with confidence; "
            "actions taken or proposed; verification; and remaining risk."
        )
    return evidence_rules + contract
