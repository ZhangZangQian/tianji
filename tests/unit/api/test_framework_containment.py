from __future__ import annotations

import ast
from pathlib import Path


def test_api_modules_import_only_framework_neutral_agent_contracts() -> None:
    """Would fail if API composition or routes imported Agent framework implementations."""
    api_root = Path("src/tianji_ops_agent/api")
    forbidden_roots = {"deepagents", "langchain", "langchain_core", "langgraph"}
    forbidden_agent_modules = {
        "tianji_ops_agent.agent.composition",
        "tianji_ops_agent.agent.model_gateway",
        "tianji_ops_agent.agent.runtime",
    }
    violations: list[str] = []

    for source in sorted(api_root.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module
                if module is None:
                    continue
                if (
                    module.partition(".")[0] in forbidden_roots
                    or module in forbidden_agent_modules
                ):
                    violations.append(f"{source.name}:{node.lineno}:{module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if (
                        alias.name.partition(".")[0] in forbidden_roots
                        or alias.name in forbidden_agent_modules
                    ):
                        violations.append(f"{source.name}:{node.lineno}:{alias.name}")

    assert violations == []
