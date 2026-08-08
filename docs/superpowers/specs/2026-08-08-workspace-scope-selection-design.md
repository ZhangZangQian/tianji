# Workspace Scope Selection Design

## Goal

Make the workspace target context selectable before a conversation starts. An operator must choose one environment and at least one cluster, may choose zero or more namespaces, and cannot change the target after the first message creates the conversation.

## Product Rules

- Environment is required and single-select.
- Cluster scope is required and multi-select.
- Namespace scope is optional and multi-select. An empty namespace selection is labeled as cluster-wide / all authorized namespaces.
- A namespace-explicit scope is required by the existing policy layer before a mutation can run; the workspace explains this when no namespace is selected.
- The target remains editable until conversation creation succeeds. It becomes read-only for the lifetime of that conversation.
- New session clears the conversation, timeline, draft, and target selection, then unlocks the controls.
- Sending remains disabled while authentication is absent, the target catalog is loading, the environment is empty, or no cluster is selected.

## Recommended Architecture

### Authenticated target catalog

Add `GET /v1/workspace/targets` to the authenticated chat API. The response is a safe, read-only catalog shaped for workspace selection:

```json
{
  "environments": [{"name": "prod"}],
  "clusters": [
    {
      "external_id": "cluster-a",
      "name": "Primary",
      "environment": "prod"
    }
  ],
  "namespaces": ["payments"],
  "allow_custom_environment": false,
  "allow_custom_namespaces": false
}
```

The server, not the browser, derives visibility:

- administrators and wildcard claims see all persisted environments and clusters;
- exact `environment:<value>`, `cluster:<value>`, and `namespace:<value>` claims limit the returned values;
- explicit environment and namespace claims are included even when no catalog record exists;
- `allow_custom_environment` is true only for administrators or `environment:*` actors;
- `allow_custom_namespaces` is true only for administrators or `namespace:*` actors;
- secrets and arbitrary metadata are never returned.

Cluster scope values use `ClusterRecord.external_id`, matching the existing conversation and executor contracts. A cluster linked to an Environment returns that Environment name. A legacy cluster without `environment_id` returns `environment: null` and remains selectable for any authorized environment.

### Repository support

Add `EnvironmentRepository.list_for_organization(organization_id)` and its PostgreSQL implementation. The catalog loads environments and clusters concurrently from the same organization-scoped repository bundle.

### Conversation validation

The create-conversation route rejects a missing environment and an empty cluster list. Existing normalization, duplicate rejection, and role authorization remain in force. Namespaces remain optional. The persisted response is authoritative and is used to lock the frontend display.

## Frontend Components and Data Flow

Create an entity-level target catalog API and a React Query hook. The hook runs only when a bearer token exists and caches under a token-independent key; the token remains memory-only and is supplied through the Authorization header.

Replace the read-only `WorkspaceContext` implementation with a controlled target selector:

- environment: searchable single-value control with catalog suggestions; free input only when the catalog grants `allow_custom_environment`;
- clusters: multi-select filtered to records whose environment matches the selected environment, plus legacy records with no environment link;
- namespaces: searchable multi-select with exact-claim suggestions; tag entry only when `allow_custom_namespaces` is true;
- locked state: the same compact context surface renders plain values instead of active inputs after conversation creation;
- loading/error states: controls are disabled while loading; catalog errors are shown inline without replacing the workspace;
- environment changes remove clusters that no longer match. Namespace selection is preserved because namespace claims are not currently modeled per cluster.

`WorkspacePage` owns the draft target scope. On first send it passes the selected scope to `createConversation(token, scope)`. If conversation creation fails, the draft and editable target remain intact. If it succeeds, the returned scope replaces the draft and the presence of `conversationId` locks the selector.

## Interaction and Accessibility

The selector remains in the current target-context location, preserving the compact two-column workbench hierarchy defined by `DESIGN.md`. The environment occupies the first column; clusters and namespaces are stacked in the second column. On narrow screens the surface becomes one column.

Every control has a visible label and accessible name. Required state and validation hints are conveyed in text, not color alone. Locked values use semantic description-list markup. The cluster-wide namespace meaning is explicit rather than represented by an ambiguous blank.

## Error Handling

- 401/403 catalog failures are displayed through the existing localized API error detail.
- An empty authorized catalog leaves the relevant control empty and the send action disabled.
- A stale selection rejected by conversation creation preserves all user input and shows the server error in the existing connection banner.
- Reset never reuses the previous conversation's target.

## Testing

Backend tests cover:

- organization-scoped environment listing;
- catalog filtering for exact claims, wildcard claims, and administrators;
- no leakage of cluster metadata;
- custom-input capability flags;
- required environment and cluster validation;
- unchanged scope authorization and persistence.

Frontend tests cover:

- authenticated catalog loading through the bearer header;
- environment-to-cluster filtering and stale cluster removal;
- required target validation and send disabling;
- namespace selection and wildcard tag entry;
- exact create-conversation payload;
- locking after successful creation;
- preserving selections after failures;
- clearing and unlocking on new session;
- responsive layout, type checking, linting, and production build.

## Out of Scope

- Live namespace discovery through the Executor.
- Editing scope on an existing conversation.
- Persisting a user's most recent target in browser storage.
- Adding environment or namespace administration screens.
