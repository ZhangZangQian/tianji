# Resource Query Kind Guidance and Suggestions Design

## Problem

`resource_query` exposes `kind` as an undocumented optional string. The Agent therefore
often uses kubectl-style resource names such as `nodes`, while the Executor passes the
value to Kubernetes dynamic discovery as a canonical Kind lookup. Kubernetes discovery
indexes the resource as `Node`, so the request fails with
`kubernetes_resource_not_found` and a generic `Kubernetes resource discovery failed.`
summary. The result neither teaches the Agent the required input format nor gives it a
safe correction to retry.

## Goals

- Make the Agent-visible schema state that `kind` is a canonical Kubernetes Kind: singular
  and PascalCase, for example `Node`, `Pod`, or `Deployment`.
- Preserve strict execution semantics: invalid resource names are not silently converted
  or accepted.
- When discovery can identify one clear correction, return an actionable `Do you mean
  '<Kind>'?` message and a machine-readable suggestion.
- Suggest canonical Kinds for common plural, case, and spelling mistakes such as
  `nodes`, `node`, and `Ndoe`.
- Avoid suggestions when the candidate is weak or ambiguous.
- Preserve the existing stable error code and retry semantics.

## Non-goals

- Do not make plural resource names or short names valid `kind` values.
- Do not automatically retry the corrected request.
- Do not implement English singularization or other handcrafted Kubernetes naming rules.
- Do not change resource discovery caching, Kubernetes authorization, or API-version
  selection behavior.
- Do not localize the existing English Kubernetes Executor messages as part of this change.

## Agent-visible schema

`ResourceQueryInput` will use Pydantic `Field` metadata so the descriptions and examples
reach the LangChain structured-tool schema presented to the model.

The `kind` field will say that it accepts the exact canonical Kubernetes Kind, in singular
PascalCase, and will explicitly contrast `Node` with invalid kubectl-style values such as
`node` and `nodes`. Its examples will include `Node`, `Pod`, and `Deployment`. Non-null
values will be constrained to 1-128 characters, matching the existing `resource_change`
Kind boundary and keeping echoed validation failures bounded.

The following related fields will also receive concise operational descriptions and
examples so the complete call contract is clear:

- `operation`: explain `discover`, `get`, `list`, `events`, and `diff` at a high level.
- `api_version`: show core and grouped examples such as `v1` and `apps/v1`.
- `namespace`: explain that it is required for namespaced resources and omitted for
  cluster-scoped resources such as `Node`.
- `name`: explain that it is required for `get` and `diff`.
- `label_selector` and `field_selector`: identify Kubernetes selector syntax.
- `limit`: state that it bounds list and event results.
- `baseline`: state that it is required only for `diff`.

The top-level `resource_query` description will instruct the Agent to call
`resource_query(operation="discover")` when it does not know the canonical Kind.

Tests will assert against the final LangChain tool `args_schema`, not only the underlying
Pydantic model, so adapter regressions cannot silently remove the guidance.

## Strict resolution and suggestion flow

The normal execution path remains unchanged:

1. `KubernetesExecutor.query` asks the facade to resolve the supplied `kind` exactly.
2. A valid canonical Kind continues immediately to namespace validation and the requested
   Kubernetes read.
3. Only a `KubernetesApiError` with
   `error_code="kubernetes_resource_not_found"` enters the suggestion path. Authorization,
   API availability, ambiguity, and other failures keep their current handling.
4. The suggestion path asks the same facade for its discovered `ResourceDescriptor`
   values. If discovery fails, the original resource-not-found result is returned; the
   secondary lookup must never replace or obscure the primary failure.
5. The input remains invalid even when a suggestion is available. The Agent must issue a
   new call with the suggested canonical Kind.

This logic belongs in `KubernetesExecutor`, rather than in the production-only facade, so
the behavior is provider-independent and can be tested through the existing
`KubernetesFacade` seam.

## Suggestion algorithm

The algorithm uses only discovery facts and conservative string similarity. It never
singularizes or pluralizes input heuristically.

For each discovered descriptor, candidate aliases are:

- the canonical `descriptor.kind`, for example `Node`;
- the Kubernetes plural `descriptor.plural`, for example `nodes`.

If `api_version` was supplied, descriptors from other API versions are ignored.

Matching proceeds as follows:

1. Normalize the requested value and aliases with Unicode `casefold()`.
2. If the normalized input exactly matches an alias that maps to one canonical Kind,
   suggest that Kind only when the original input is not already that exact canonical
   spelling. This handles `node` and `nodes` without producing a useless `Node` to `Node`
   self-suggestion when discovery state is inconsistent.
3. Otherwise calculate `difflib.SequenceMatcher` similarity between the input and every
   alias. A canonical Kind's score is the highest score of its aliases.
4. The best candidate must score at least `0.75`. This admits a simple transposition such
   as `Ndoe` to `Node` while rejecting unrelated values such as `pod` to `Node`.
5. If a second canonical Kind is within `0.10` of the best score, the result is ambiguous
   and no suggestion is returned.
6. Candidate ordering is deterministic so identical discovery data always produces the
   same result.

The matching helper will be a pure function over the requested kind, optional API version,
and discovered descriptors. This keeps threshold and ambiguity behavior independently
testable.

## Error contract

When a unique suggestion exists, return:

```json
{
  "status": "failed",
  "error_code": "kubernetes_resource_not_found",
  "retryable": false,
  "summary": "Kubernetes resource kind 'nodes' was not found. Do you mean 'Node'?",
  "data": {
    "requested_kind": "nodes",
    "suggested_kind": "Node"
  }
}
```

When discovery succeeds but there is no safe suggestion, return:

```json
{
  "status": "failed",
  "error_code": "kubernetes_resource_not_found",
  "retryable": false,
  "summary": "Kubernetes resource kind 'unknown' was not found. Use resource_query with operation='discover' to list available kinds.",
  "data": {
    "requested_kind": "unknown"
  }
}
```

The error code remains `kubernetes_resource_not_found`, and retrying the same invalid input
remains non-retryable. The structured `suggested_kind` enables the Agent to correct its next
call without parsing prose.

## Failure isolation

- If exact resolution succeeds, suggestion discovery is never called.
- If exact resolution is ambiguous, the existing `kubernetes_resource_ambiguous` response
  is preserved.
- If the Kubernetes API denies or cannot serve discovery, the original error mapping is
  preserved and no speculative suggestion is emitted.
- If aliases map to more than one canonical Kind, no suggestion is emitted.
- Result-size and redaction behavior remain unchanged; resource Kind strings are bounded by
  the tool input contract and contain no Kubernetes object payloads.

## Testing

Tests will be written before production changes and will cover:

1. The final Agent-visible LangChain schema contains the `kind` format requirements,
   examples, related field descriptions, and discover-first guidance.
2. Exact canonical `Node` succeeds without an extra discovery request.
3. `nodes` suggests `Node` through an exact plural alias match.
4. `node` suggests `Node` through case-insensitive canonical matching.
5. `Ndoe` suggests `Node` through the conservative similarity path.
6. A weak match returns no suggestion and instructs the Agent to use `discover`.
7. Two near-equal candidates return no suggestion.
8. A supplied `api_version` excludes candidates from other versions.
9. Suggestion discovery failure preserves the original resource-not-found failure.
10. Existing dynamic-resolution, namespace, and structured-result tests continue to pass.

## Files affected

- `src/tianji_ops_agent/tools/builtins.py`: Agent-visible field metadata and tool
  description.
- `src/tianji_ops_agent/executor/kubernetes.py`: strict resource-not-found interception,
  pure suggestion helper, and actionable failure construction.
- `tests/unit/agent/test_tool_adapters.py`: final structured-tool schema assertions.
- `tests/unit/executor/test_kubernetes.py`: suggestion algorithm and Executor behavior tests.
