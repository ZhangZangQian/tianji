# Streamed Tool-Call Arguments Design

## Problem

DeepSeek tool calls arrive as `AIMessageChunk.tool_call_chunks`, where one
tool's JSON arguments may be split across multiple chunks. Tianji currently
groups chunks into call lanes, concatenates every argument fragment, and runs
strict `json.loads()` at the end of the model turn. A truncated, repeated, or
cumulative terminal fragment therefore raises
`incomplete tool-call arguments at end of model turn` and fails the entire run.

Production evidence shows that the Kubernetes tools themselves completed:

1. `discover({})` succeeded and returned an empty configured-cluster list.
2. `resource_query({"operation": "discover"})` completed with the expected
   `tool_cluster_scope_required` result because no cluster was selected.
3. A later streamed tool call failed during argument translation before a
   `ToolCallProposed` event could be persisted.

The defect is therefore in the framework stream translation boundary, not the
Kubernetes executor or cluster gateway.

## Goals

- Keep independent and unindexed parallel tool calls in separate lanes.
- Accept ordinary fragmented JSON arguments.
- Recover safely from repeated or cumulative complete terminal fragments.
- Match LangChain's partial-JSON behavior when the provider ends a valid JSON
  prefix early.
- Prevent one malformed call from turning a completed model turn into an
  unhandled runtime parsing failure.
- Make the distinction between cluster discovery and in-cluster API discovery
  explicit to the model.

## Non-goals

- Changing Kubernetes executor behavior.
- Renaming the stable tool names.
- Adding provider-specific branching for DeepSeek.
- Retrying arbitrary model turns or changing run budget policy.

## Design

### Per-lane argument resolution

The existing `_ToolCallAccumulator` and `_tool_call_chunk_key()` behavior will
remain responsible for lane identity and ordering. Each `_PendingToolCall`
continues to retain its argument fragments.

At model-turn completion, each lane resolves arguments with the following
provider-neutral precedence:

1. Parse the concatenation of all fragments with strict JSON. This preserves
   the standard delta-stream path.
2. If concatenation is invalid, inspect fragments from newest to oldest and
   use the newest independently valid JSON value. This recovers repeated or
   cumulative terminal payloads without duplicating their prefix.
3. If no fragment is independently complete, parse the concatenated value with
   LangChain's `parse_partial_json`. This matches the semantics used by
   `AIMessageChunk.tool_calls` for truncated JSON prefixes.
4. If all strategies fail, omit that malformed call from proposal events and
   continue translating valid sibling calls. The malformed call must not raise
   the current generic `ValueError` across the whole runtime boundary.

Parsed non-object JSON values retain the existing `{"value": parsed}`
normalization.

### Tool semantics

The LangChain-facing tool descriptions will be derived from the stable tool
specification rather than the current generic
`Execute governed operations tool '<name>'` text.

- `discover`: list configured clusters visible in the current organization;
  use it to answer which clusters are available.
- `resource_query`: query Kubernetes resources inside a selected cluster;
  its `discover` operation discovers API resource kinds, not configured
  clusters, and requires cluster scope.

Other tools keep concise descriptions of their existing purpose. No schema or
authorization behavior changes.

## Error handling

- A recoverable fragment pattern produces the same `ToolCallProposed` event as
  a normal stream.
- An unrecoverable malformed lane produces no proposal for that lane.
- Valid sibling lanes are still proposed in their original order.
- The runtime may finish with the model's text and other valid events; stream
  translation must not synthesize or execute a tool call with unknown JSON.

## Testing

Regression tests will exercise the real `DeepAgentRuntime` stream boundary:

- standard indexed fragmentation;
- DeepSeek empty arguments split as `""` followed by `"{}"`;
- repeated complete JSON terminal fragments;
- cumulative complete terminal fragments after an earlier prefix;
- truncated JSON resolved with LangChain partial parsing;
- multiple unindexed fragmented calls kept separate;
- one malformed lane alongside one valid lane, preserving the valid call and
  avoiding `run_failed`;
- tool descriptions distinguish configured-cluster discovery from in-cluster
  API discovery.

The focused runtime tests, complete Python unit suite, Ruff checks, and mypy
checks will be run before completion.
