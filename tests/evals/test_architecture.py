import ast
from pathlib import Path


def test_eval_modules_do_not_import_agent_framework_types() -> None:
    """Would fail if eval orchestration leaked LangChain, LangGraph, or Deep Agents types."""
    eval_root = Path(__file__).parent
    forbidden_roots = {"deepagents", "langchain", "langchain_core", "langgraph"}
    violations: list[str] = []

    for source in sorted(eval_root.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module
                if module is not None and module.partition(".")[0] in forbidden_roots:
                    violations.append(f"{source.name}:{node.lineno}:{module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.partition(".")[0] in forbidden_roots:
                        violations.append(f"{source.name}:{node.lineno}:{alias.name}")

    assert violations == []
