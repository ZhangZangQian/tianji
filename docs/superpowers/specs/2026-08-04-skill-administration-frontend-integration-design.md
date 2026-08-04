# Skill Administration Frontend Integration Design

**Status:** Approved by the user's standing instruction to apply the recommended option without further checkpoints.

**Date:** 2026-08-04

## 1. Objective

Complete Task 14 as a usable administrator workflow, not a backend-only capability. An administrator can inspect reference and installed Agent Skills for one Agent profile, upload a ZIP, enable or disable an immutable installed version, and upgrade an enabled Skill without leaving the formal React workbench.

The feature extends the production frontend skeleton created in Task 13. It does not add a temporary page, a second frontend state system, or a new top-level navigation destination.

## 2. Selected Direction

- Keep the existing `/admin` route and Administration navigation item.
- Replace the read-only Skills catalog card with a formal Skill administration section.
- Use Ant Design cards, table, status tags, buttons, alerts, Select/Input controls, and a Drawer for ZIP actions.
- Use TanStack Query for the Skill read model and all mutations.
- Add Feature-Sliced modules under `entities/skill` and `features/skill-administration`; `pages/admin` only composes them with the existing cluster/model catalogs.
- Keep the bearer token in the existing in-memory Zustand store. It must not appear in URLs, query keys, form defaults, logs, or persisted browser storage.
- Upload the ZIP as the raw request body. The client rejects files larger than 2 MiB before sending, while the backend remains authoritative for archive safety.

## 3. Backend Read Model

The existing mutation routes remain stable:

```text
POST /v1/admin/skills/install
POST /v1/admin/skills/{name}/{digest}/enable?profile={profile}
POST /v1/admin/skills/{name}/{digest}/disable?profile={profile}
POST /v1/admin/skills/{name}/upgrade?profile={profile}
```

`GET /v1/admin/skills` becomes the organization-scoped management read seam:

```text
GET /v1/admin/skills?profile=default
```

Response:

```json
{
  "profile": "default",
  "reference": [
    {
      "name": "workload-health",
      "description": "Diagnose workload health from bounded evidence."
    }
  ],
  "installed": [
    {
      "id": "installed-skill-id",
      "name": "safe",
      "digest": "sha256-content-digest",
      "version": "sha256-content-digest",
      "description": "Use when safe.",
      "created_at": "2026-08-04T00:00:00Z",
      "enabled": true,
      "assignment_id": "assignment-id"
    }
  ]
}
```

The route derives organization identity only from the authenticated administrator. `profile` is validated with the same identifier rules used by Skill assignment mutations. The response never exposes filesystem paths, arbitrary metadata, another organization's content, or assignments for a different profile.

The repository seam gains `installed_skills.list_for_organization(organization_id)`. The route loads the selected profile assignments once, indexes them by installed Skill ID, and returns every immutable installed version for the organization with its selected-profile state. Sorting is deterministic by Skill name, newest creation time first, then digest.

## 4. Frontend Module Architecture

```text
web/src/
  entities/skill/
    api/skills.ts
    model/types.ts
    ui/SkillVersionTable.tsx

  features/skill-administration/
    api/useSkillAdministration.ts
    ui/SkillAdministration.tsx
    ui/SkillPackageDrawer.tsx

  pages/admin/
    AdminPage.tsx
    AdminPage.test.tsx
```

Dependencies remain downward only:

```text
pages -> features -> entities -> shared
```

`entities/skill` owns the transport types, query key factory, management read request, raw-ZIP mutation functions, and version table presentation. `features/skill-administration` owns profile selection, drawer state, validation, mutation coordination, user feedback, and the action rules. `AdminPage` does not know endpoint construction or mutation payload details.

The Skill module has one external interface for the page:

```tsx
<SkillAdministration />
```

This keeps archive handling, query invalidation, and assignment state local to the feature rather than spreading them through the page.

## 5. User Experience

The Administration page keeps the existing Clusters and Models catalog cards. The Skills area contains:

- A section header with the selected Agent profile and an “Install Skill” action.
- A profile selector initialized to `default`; values must match `[A-Za-z0-9][A-Za-z0-9_-]{0,127}`.
- A compact reference-Skills list labelled as built in and read-only.
- An installed-version table grouped visually by Skill name, showing version/digest abbreviation, description, installation time, and enabled state for the selected profile.
- Row actions:
  - Enable when the version is not enabled.
  - Disable when the version is enabled.
  - Upgrade for the selected Skill name, opening the ZIP drawer.
- An empty state that explains how to install the first organization Skill.

The Drawer has two modes:

- **Install:** accepts one `.zip` file and sends it to `/skills/install`.
- **Upgrade:** displays the immutable Skill name, accepts one `.zip`, and sends it to the upgrade route for the selected profile.

Only one file is held in local component state. The file is never converted to base64, persisted, or placed in application-wide state. The Drawer clears the file after success, close, token replacement, or mode replacement.

## 6. State and Mutation Semantics

The query key is:

```ts
skillKeys.management(profile) // ['admin', 'skills', 'management', profile]
```

The token is read inside the query or mutation function from the memory-only auth store and is never part of the key. Authentication replacement already clears the shared QueryClient, preventing the prior actor's Skill data from remaining visible.

Mutation success invalidates only `skillKeys.all` and leaves clusters, models, workspace, and other administration data untouched. Buttons and Drawer submit are disabled while the relevant mutation is pending. The UI does not optimistically change enabled state because the backend assignment transaction is authoritative.

Install success shows the installed name and abbreviated digest but does not silently enable it. The newly installed version appears after invalidation and can be enabled explicitly for the selected profile. Upgrade is atomic on the server and returns the new enabled assignment; after invalidation the table shows the old version disabled and the new version enabled.

## 7. Error Handling and Security

- Reject a missing file, non-ZIP filename, empty file, and file larger than exactly 2 MiB before upload.
- Treat the server's safe `ApiError.detail` as display text only.
- Keep the Drawer open with the chosen file after a failed request so the administrator can retry or replace it.
- Render all Skill names, descriptions, versions, digests, and errors as React text; `dangerouslySetInnerHTML` remains forbidden.
- Encode Skill name, digest, and profile query values before constructing mutation paths.
- Never expose `content_root`, reference filesystem paths, raw manifest metadata, archive member names, or audit payloads through this read model.
- Preserve server enforcement for administrator role, organization isolation, archive limits, content digesting, tool allowlists, transaction atomicity, and runtime activation.

## 8. Accessibility and Responsive Behavior

- The profile selector, table actions, upload control, Drawer close, and submit controls are keyboard accessible and have explicit accessible names.
- Enabled state uses both text and color.
- Mutation success and failure use Ant Design message/alert semantics with screen-reader-visible text.
- On narrow screens, the installed-version table uses horizontal scrolling; action controls remain reachable without creating a second mobile-only workflow.

## 9. Testing and Verification

Backend tests cover:

- Administrator-only management read access.
- Organization isolation and exact profile assignment projection.
- All immutable versions returned with only the selected profile's enabled assignment.
- Deterministic ordering and safe response fields without filesystem paths.
- PostgreSQL and in-memory repository listing behavior.

Frontend tests cover:

- Authenticated management read with the token absent from URL and query key.
- Profile changes fetch the matching read model and remove stale prior-profile rows while pending.
- Install client-side 2 MiB validation and raw ZIP request body.
- Enable, disable, and upgrade endpoint encoding and selected-profile forwarding.
- Pending controls, success invalidation, error retention, and Drawer reset.
- Mutation success invalidates Skill queries only.
- Token replacement removes the prior actor's management data.

Mandatory gates:

```bash
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run test -- --run
npm --prefix web run build
uv run pytest -q
uv run mypy src
uv run ruff check .
uv run python -m compileall -q src tests
uv lock --check
docker compose config -q
git diff --check
```

## 10. Non-Goals

- A new top-level Skills route or navigation item.
- Deleting installed immutable Skill content.
- Editing Skill manifests in the browser.
- A marketplace, remote registry, signing authority, approval workflow, or dependency resolver.
- Persisted profile catalogs or browser-stored profile preferences.
- Automatic enabling immediately after install.
- Displaying raw ZIP contents, server paths, arbitrary metadata, or audit internals.
