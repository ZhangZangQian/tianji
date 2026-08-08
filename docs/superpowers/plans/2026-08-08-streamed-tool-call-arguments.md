# Streamed Tool-Call Arguments Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent streamed DeepSeek tool-call argument variants from failing an entire run and clarify the two Kubernetes discovery tool semantics.

**Architecture:** Preserve Tianji's existing per-lane accumulator because it correctly separates unindexed parallel calls. Resolve each lane with strict concatenated JSON, then a newest-complete-fragment fallback, then LangChain partial JSON; subsequently isolate unrecoverable lanes so valid siblings survive. Store model-facing descriptions in `ToolSpec` and pass them through the LangChain adapter.

**Tech Stack:** Python 3.12/3.13, LangChain Core `AIMessageChunk` and `parse_partial_json`, Deep Agents, Pydantic, pytest, Ruff, mypy.

## Global Constraints

- Do not change Kubernetes executor, gateway, authorization, or budget behavior.
- Do not rename the six stable operations tools.
- Do not add DeepSeek-specific conditionals; recovery must remain provider-neutral.
- Preserve independent ordering and identity for indexed and unindexed parallel tool calls.
- Use the real `DeepAgentRuntime` stream boundary for regression tests.

---

### Task 1: Recover valid streamed argument variants

**Files:**
- Modify: `tests/unit/agent/test_runtime_chat.py`
- Modify: `src/tianji_ops_agent/agent/runtime.py:305-440`

**Interfaces:**
- Consumes: `_PendingToolCall.argument_parts: list[str]` and the existing lane accumulator.
- Produces: `_parse_tool_arguments(argument_parts: Sequence[str]) -> dict[str, object]`, supporting strict, repeated/cumulative, and partial JSON forms.

- [ ] **Step 1: Add a reusable streamed-chunk test model**

Add a model that emits a supplied sequence on its first turn and a final text response after the tool result:

```python
class ToolCallChunkSequenceChatModel(CapturingChatModel):
    chunks: tuple[AIMessageChunk, ...]

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        del stop, run_manager, kwargs
        self.request_texts.append("\n".join(str(message.content) for message in messages))
        if any(isinstance(message, ToolMessage) for message in messages):
            yield ChatGenerationChunk(
                message=AIMessageChunk(content="Tool handled", chunk_position="last")
            )
            return
        for chunk in self.chunks:
            yield ChatGenerationChunk(message=chunk)
```

- [ ] **Step 2: Write failing runtime tests for provider variants**

Add three tests that run `DeepAgentRuntime` with a `resource_query(kind: str)` tool and assert one proposal with `{"kind": "Pod"}`:

```python
async def test_repeated_complete_tool_arguments_use_terminal_json(tmp_path: Path) -> None:
    chunks = (
        AIMessageChunk(content="", tool_call_chunks=[{
            "name": "resource_query", "args": '{"kind":"Pod"}',
            "id": "call-repeated", "index": 0, "type": "tool_call_chunk",
        }]),
        AIMessageChunk(content="", tool_call_chunks=[{
            "name": None, "args": '{"kind":"Pod"}',
            "id": None, "index": 0, "type": "tool_call_chunk",
        }], chunk_position="last"),
    )
```

The cumulative case emits `'{"kind":'` followed by the complete terminal
`'{"kind":"Pod"}'`. The truncated case emits only
`'{"kind":"Pod"'` on the last chunk. Each test must assert no `run_failed` and one completed tool call.

- [ ] **Step 3: Run the new tests and verify RED**

Run:

```bash
uv run pytest -q tests/unit/agent/test_runtime_chat.py -k 'repeated_complete or cumulative_complete or truncated_tool_arguments'
```

Expected: all three tests fail because the current concatenation reaches strict `json.loads()` and produces `run_failed` instead of the expected proposal.

- [ ] **Step 4: Implement provider-neutral argument recovery**

Import LangChain's parser and change the helper to consume fragments:

```python
from langchain_core.utils.json import parse_partial_json


def _normalize_tool_arguments(parsed: object) -> dict[str, object]:
    if isinstance(parsed, dict):
        return parsed
    return {"value": parsed}


def _parse_tool_arguments(argument_parts: Sequence[str]) -> dict[str, object]:
    joined = "".join(argument_parts)
    strict_candidates = (joined or "{}", *reversed(argument_parts))
    for candidate in strict_candidates:
        try:
            return _normalize_tool_arguments(json.loads(candidate))
        except json.JSONDecodeError:
            continue
    try:
        return _normalize_tool_arguments(parse_partial_json(joined or "{}"))
    except json.JSONDecodeError as exc:
        raise ValueError("incomplete tool-call arguments at end of model turn") from exc
```

Update `_finish_pending_tool_calls()` to call
`_parse_tool_arguments(pending.argument_parts)` instead of pre-joining the strings.

- [ ] **Step 5: Run focused and existing stream tests and verify GREEN**

Run:

```bash
uv run pytest -q tests/unit/agent/test_runtime_chat.py -k 'tool_arguments or unindexed_tool_calls'
```

Expected: the new provider-variant tests and existing fragmented/unindexed tests pass.

- [ ] **Step 6: Commit Task 1**

```bash
git add src/tianji_ops_agent/agent/runtime.py tests/unit/agent/test_runtime_chat.py
git commit -m "fix: recover streamed tool call arguments"
```

---

### Task 2: Isolate unrecoverable tool-call lanes

**Files:**
- Modify: `tests/unit/agent/test_runtime_chat.py`
- Modify: `src/tianji_ops_agent/agent/runtime.py:358-440`

**Interfaces:**
- Consumes: `_parse_tool_arguments(argument_parts: Sequence[str])` from Task 1.
- Produces: `_parse_tool_arguments(...) -> dict[str, object] | None`; `None` means the lane is invalid and must not be proposed.

- [ ] **Step 1: Write a failing valid-sibling regression test**

Create a streamed model turn containing two indexed lanes on its final chunk:

```python
AIMessageChunk(
    content="",
    tool_call_chunks=[
        {
            "name": "discover", "args": "{}", "id": "call-valid",
            "index": 0, "type": "tool_call_chunk",
        },
        {
            "name": "resource_query", "args": "not-json", "id": "call-invalid",
            "index": 1, "type": "tool_call_chunk",
        },
    ],
    chunk_position="last",
)
```

Use a no-argument `discover` tool. Assert that `call-valid` is proposed and completed, `call-invalid` is not proposed, and the event list does not contain `run_failed`.

- [ ] **Step 2: Run the sibling test and verify RED**

Run:

```bash
uv run pytest -q tests/unit/agent/test_runtime_chat.py -k 'malformed_tool_call_preserves_valid_sibling'
```

Expected: FAIL because `not-json` raises the current runtime-wide `ValueError` before any proposal events are returned.

- [ ] **Step 3: Skip only the unrecoverable lane**

Change `_parse_tool_arguments()` to return `None` when both strict and partial parsing fail:

```python
def _parse_tool_arguments(
    argument_parts: Sequence[str],
) -> dict[str, object] | None:
    joined = "".join(argument_parts)
    strict_candidates = (joined or "{}", *reversed(argument_parts))
    for candidate in strict_candidates:
        try:
            return _normalize_tool_arguments(json.loads(candidate))
        except json.JSONDecodeError:
            continue
    try:
        return _normalize_tool_arguments(parse_partial_json(joined or "{}"))
    except json.JSONDecodeError:
        return None
```

Filter the lane in `_finish_pending_tool_calls()`:

```python
arguments = _parse_tool_arguments(pending.argument_parts)
if arguments is None:
    continue
```

Always clear the accumulator after processing, including when every lane is invalid.

- [ ] **Step 4: Run the sibling and provider-variant tests and verify GREEN**

Run:

```bash
uv run pytest -q tests/unit/agent/test_runtime_chat.py -k 'tool_arguments or malformed_tool_call or unindexed_tool_calls'
```

Expected: all selected tests pass; valid siblings retain their original ordering and IDs.

- [ ] **Step 5: Strengthen the existing unindexed test fixture**

Change `MultipleUnindexedToolCallsChatModel` to emit the two calls as two
position-matched chunks: first `'{"kind":'` fragments with IDs, then
`'"Pod"}'` and `'"Service"}'` fragments without IDs or indexes. Keep the existing assertions unchanged.

- [ ] **Step 6: Re-run the strengthened unindexed test**

Run:

```bash
uv run pytest -q tests/unit/agent/test_runtime_chat.py -k 'multiple_complete_unindexed_tool_calls_remain_distinct'
```

Expected: PASS, proving lane isolation survives the parser change.

- [ ] **Step 7: Commit Task 2**

```bash
git add src/tianji_ops_agent/agent/runtime.py tests/unit/agent/test_runtime_chat.py
git commit -m "fix: isolate malformed streamed tool calls"
```

---

### Task 3: Clarify model-facing tool semantics

**Files:**
- Create: `tests/unit/agent/test_tool_adapters.py`
- Modify: `src/tianji_ops_agent/tools/registry.py:14-25`
- Modify: `src/tianji_ops_agent/tools/builtins.py:258-298,394-412`
- Modify: `src/tianji_ops_agent/agent/tool_adapters.py:78-105`

**Interfaces:**
- Produces: `ToolSpec.description: str | None = None`.
- Consumes: `_build_tool_adapter()` uses `spec.description` when present and preserves the generic fallback for third-party/test specs.

- [ ] **Step 1: Write a failing description test through the real adapter**

Build and register `BuiltInToolSet` with unused dependency stubs, adapt the specs with one organization-wide scope, then assert:

```python
descriptions = {tool.name: tool.description for tool in tools}
assert descriptions["discover"] == (
    "List configured Kubernetes clusters visible to the current organization. "
    "Use this tool to answer which clusters are available."
)
assert descriptions["resource_query"] == (
    "Query Kubernetes resources inside a selected cluster. The discover operation "
    "lists API resource kinds within that cluster; it does not list configured clusters."
)
```

- [ ] **Step 2: Run the description test and verify RED**

Run:

```bash
uv run pytest -q tests/unit/agent/test_tool_adapters.py
```

Expected: FAIL because both adapters currently expose only the generic `Execute governed operations tool ...` description.

- [ ] **Step 3: Add descriptions to stable tool metadata**

Extend `ToolSpec` without breaking existing manual constructors:

```python
description: str | None = None
```

Extend `_spec()` with a keyword-only `description: str | None = None`, pass it into `ToolSpec`, and assign concise descriptions to all six built-ins. Use the exact strings asserted above for `discover` and `resource_query`.

- [ ] **Step 4: Pass registered descriptions through the adapter**

Change `StructuredTool.from_function()` to use:

```python
description=(
    spec.description
    or f"Execute governed operations tool '{spec.name}'."
),
```

- [ ] **Step 5: Run adapter, gateway, and built-in contract tests**

Run:

```bash
uv run pytest -q \
  tests/unit/agent/test_tool_adapters.py \
  tests/unit/tools/test_gateway.py \
  tests/contract/test_builtin_tools.py
```

Expected: all selected tests pass, including specs that rely on the generic fallback.

- [ ] **Step 6: Commit Task 3**

```bash
git add \
  src/tianji_ops_agent/tools/registry.py \
  src/tianji_ops_agent/tools/builtins.py \
  src/tianji_ops_agent/agent/tool_adapters.py \
  tests/unit/agent/test_tool_adapters.py
git commit -m "fix: clarify cluster discovery tool semantics"
```

---

### Task 4: Full verification and review

**Files:**
- Verify all modified files from Tasks 1-3.

**Interfaces:**
- Consumes: completed implementation and regression tests.
- Produces: verification evidence and review-ready commits.

- [ ] **Step 1: Run the complete Python unit and contract suites**

```bash
uv run pytest -q tests/unit tests/contract
```

Expected: zero failures and zero warnings.

- [ ] **Step 2: Run static checks**

```bash
uv run ruff check src tests
uv run mypy src
```

Expected: both commands exit successfully with no errors.

- [ ] **Step 3: Re-run the exact regression selection**

```bash
uv run pytest -q tests/unit/agent/test_runtime_chat.py \
  -k 'repeated_complete or cumulative_complete or truncated_tool_arguments or malformed_tool_call or unindexed_tool_calls'
```

Expected: all regression cases pass and no event sequence contains `run_failed` for a recoverable or isolated malformed lane.

- [ ] **Step 4: Inspect repository state**

```bash
git status --short
git diff --check HEAD~3..HEAD
git log --oneline -4
```

Expected: no uncommitted implementation files, no whitespace errors, and three focused implementation commits after the design/plan commits.

- [ ] **Step 5: Request code review**

Provide the reviewer with the design document, this plan, the base commit before Task 1, and current `HEAD`. Address all Critical and Important findings, then repeat Steps 1-4 if code changes.
