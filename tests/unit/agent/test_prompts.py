from tianji_ops_agent.agent.prompts import build_system_prompt
from tianji_ops_agent.domain.states import OperationSnapshot, OperationStatus


def test_prompt_includes_language_guidance_zh():
    prompt = build_system_prompt(locale="zh-CN")
    assert "中文" in prompt


def test_prompt_includes_language_guidance_en():
    prompt = build_system_prompt(locale="en-US")
    assert "English" in prompt


def test_operation_contract_retained_in_zh():
    prompt = build_system_prompt(
        operation=OperationSnapshot(
            tool_name="resource_change",
            status=OperationStatus.INVESTIGATING,
        ),
        locale="zh-CN",
    )
    assert "影响" in prompt or "impact" in prompt
