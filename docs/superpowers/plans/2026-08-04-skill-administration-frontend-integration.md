# Skill Administration Frontend Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete Task 14 with an organization-scoped Skill management read model and a production-shaped React administrator workflow for ZIP install, profile assignment enable/disable, and atomic upgrade.

**Architecture:** `SkillService` remains the deep backend module for installed-version and assignment semantics; the admin route combines its safe organization/profile projection with reference Skill metadata. The frontend adds an `entities/skill` transport module and one `SkillAdministration` feature that owns profile selection, raw-ZIP mutations, query invalidation, and the Ant Design management UI inside the existing `/admin` page.

**Tech Stack:** Python 3.12, FastAPI, PostgreSQL/psycopg, pytest, React 19.2.7, TypeScript 5.9.3, Ant Design 6.5.0, TanStack Query 5.90.3, Zustand 5.0.12, Vitest 4.1.6, React Testing Library 16.3.2.

## Global Constraints

- Keep the existing `/admin` route and Administration navigation item; do not add a top-level Skills route.
- Frontend dependencies point downward only: `app/pages -> features -> entities -> shared`.
- The bearer token remains memory-only and must not appear in URLs, query keys, file state outside the Drawer, logs, or browser persistence.
- `GET /v1/admin/skills?profile={profile}` returns only the authenticated organization, the exact selected profile assignment state, and allowlisted fields; never return filesystem paths or arbitrary manifest metadata.
- Profile values must match `[A-Za-z0-9][A-Za-z0-9_-]{0,127}` and default to `default` in the frontend.
- Upload ZIP bytes as the raw request body. Reject missing, empty, non-`.zip`, and files larger than exactly `2 * 1024 * 1024` bytes in the client; backend validation remains authoritative.
- Install does not automatically enable a Skill. Upgrade remains the server's atomic install-and-switch operation.
- Mutation success invalidates only Skill administration queries; no optimistic assignment updates.
- Render untrusted Skill/error text as React text. `dangerouslySetInnerHTML` is forbidden.
- Preserve Task 14 runtime activation, organization/profile isolation, immutable content-root checks, archive security, transaction atomicity, and read-only Skill permissions.
- `.idea/` remains untracked, untouched, and uncommitted.
- Use TDD for every behavior change. All available pytest and frontend gates are mandatory.

---

### Task 1: Add the organization/profile Skill management read model

**Files:**
- Modify: `src/tianji_ops_agent/storage/repositories.py`
- Modify: `src/tianji_ops_agent/skills/service.py`
- Modify: `src/tianji_ops_agent/api/routes_admin.py`
- Modify: `tests/integration/api/test_skill_admin.py`
- Modify: `tests/integration/test_postgres_repositories.py`

**Interfaces:**
- Produces: `InstalledSkillRepository.list_for_organization(organization_id: str) -> tuple[InstalledSkillRecord, ...]`.
- Produces: `ManagedSkillVersion` and `SkillService.list_installed(org_id, profile, actor) -> tuple[ManagedSkillVersion, ...]`.
- Produces: `GET /v1/admin/skills?profile={profile}` with `{profile, reference, installed}`.
- Preserves: the four existing Skill mutation routes and their response contracts.

- [ ] **Step 1: Write failing API projection tests**

Extend `tests/integration/api/test_skill_admin.py` with a real route test that installs two versions of `safe`, creates assignments for `default` and `canary`, adds a foreign-organization record to the fake repository, and asserts the exact response for `profile=default`:

```python
response = await client.get("/v1/admin/skills?profile=default")

assert response.status_code == 200
payload = response.json()
assert payload["profile"] == "default"
assert payload["reference"] == [
    {"name": "reference", "description": "Built-in reference Skill."}
]
assert [item["digest"] for item in payload["installed"]] == [new_digest, old_digest]
assert payload["installed"][0]["enabled"] is True
assert payload["installed"][0]["assignment_id"] == default_assignment.id
assert payload["installed"][1]["enabled"] is False
assert payload["installed"][1]["assignment_id"] is None
assert all("content_root" not in item and "path" not in item for item in payload["installed"])
assert all(item["name"] != "foreign" for item in payload["installed"])
```

Add separate tests asserting an invalid profile returns `400`, an ordinary operator returns `403`, and `profile=canary` does not reuse the default assignment state.

- [ ] **Step 2: Run the API test and verify RED**

Run:

```bash
uv run pytest tests/integration/api/test_skill_admin.py -q
```

Expected: FAIL because the route still returns the reference-only list and the fake installed repository has no organization listing seam.

- [ ] **Step 3: Write a failing PostgreSQL repository test**

In `tests/integration/test_postgres_repositories.py`, persist two records for organization A and one for organization B, then assert:

```python
records = await repositories.installed_skills.list_for_organization(org_a.id)
assert [(item.name, item.digest) for item in records] == [
    ("alpha", "new-digest"),
    ("alpha", "old-digest"),
]
```

Use distinct `created_at` values and require ordering by `name ASC, created_at DESC, digest ASC`.

- [ ] **Step 4: Run the PostgreSQL test and verify RED**

Run:

```bash
uv run pytest tests/integration/test_postgres_repositories.py::test_installed_skills_list_for_organization_is_isolated_and_deterministic -q
```

Expected: FAIL with `AttributeError` because `list_for_organization` does not exist.

- [ ] **Step 5: Implement the repository listing seam**

Add the protocol method:

```python
async def list_for_organization(
    self, organization_id: str
) -> tuple[InstalledSkillRecord, ...]: ...
```

Implement the PostgreSQL adapter with an organization predicate and deterministic order:

```sql
SELECT * FROM installed_skills
WHERE organization_id = %s
ORDER BY name ASC, created_at DESC, digest ASC
```

Update every Task 14 test fake that satisfies the installed-Skill repository protocol with the same organization filter and deterministic ordering. Do not add a production-only in-memory repository.

- [ ] **Step 6: Implement the safe SkillService projection**

Add this immutable result type:

```python
@dataclass(frozen=True)
class ManagedSkillVersion:
    id: str
    name: str
    digest: str
    version: str
    description: str
    created_at: datetime
    enabled: bool
    assignment_id: str | None
```

Add:

```python
async def list_installed(
    self, *, org_id: str, profile: str, actor: Actor
) -> tuple[ManagedSkillVersion, ...]:
```

The method must call the existing actor/organization/profile validators, load installed versions for only `org_id`, load assignments for only `(org_id, profile)`, reject any mismatched assignment organization or unknown installed ID, and project description only when `record.metadata["description"]` is a string. Index assignments by installed ID; an enabled assignment yields `enabled=True`, while a disabled assignment remains visible with its `assignment_id` and `enabled=False`. Return repository order unchanged.

- [ ] **Step 7: Replace the admin Skill GET response**

Keep reference metadata sourced from `SkillRegistry`, but remove the absolute path. Require `profile: str` as a query parameter with default `default`, call `SkillService.list_installed`, and return:

```python
{
    "profile": profile,
    "reference": [
        {"name": metadata.name, "description": metadata.description}
        for metadata in reference_skills
    ],
    "installed": [
        {
            "id": item.id,
            "name": item.name,
            "digest": item.digest,
            "version": item.version,
            "description": item.description,
            "created_at": item.created_at.isoformat(),
            "enabled": item.enabled,
            "assignment_id": item.assignment_id,
        }
        for item in installed
    ],
}
```

Translate `InvalidSkillPackage` to HTTP `400`. Keep `require_admin`; do not accept organization identity from the request.

- [ ] **Step 8: Make focused backend tests GREEN**

Run:

```bash
uv run pytest tests/integration/api/test_skill_admin.py tests/unit/skills/test_package_service.py tests/unit/skills/test_enabled_resolver.py tests/integration/test_postgres_repositories.py::test_installed_skills_list_for_organization_is_isolated_and_deterministic -q
```

Expected: all selected tests pass.

- [ ] **Step 9: Run backend static gates and commit**

Run:

```bash
uv run mypy src
uv run ruff check .
uv run python -m compileall -q src tests
git diff --check
```

Commit:

```bash
git add src/tianji_ops_agent/storage/repositories.py src/tianji_ops_agent/skills/service.py src/tianji_ops_agent/api/routes_admin.py tests/integration/api/test_skill_admin.py tests/integration/test_postgres_repositories.py
git commit -m "feat: expose skill administration read model"
```

---

### Task 2: Add the typed Skill entity transport and mutation module

**Files:**
- Create: `web/src/entities/skill/model/types.ts`
- Create: `web/src/entities/skill/api/skills.ts`
- Create: `web/src/entities/skill/api/skills.test.ts`
- Create: `web/src/features/skill-administration/api/useSkillAdministration.ts`
- Create: `web/src/features/skill-administration/api/useSkillAdministration.test.tsx`
- Modify: `web/src/app/router.test.tsx`
- Modify: `web/src/pages/admin/AdminPage.test.tsx`

**Interfaces:**
- Produces: `SkillManagement`, `InstalledSkillVersion`, and `ReferenceSkill` transport types.
- Produces: `skillKeys`, `getSkillManagement`, `installSkill`, `setSkillEnabled`, and `upgradeSkill`.
- Produces: `useSkillManagement(profile)`, `useInstallSkill()`, `useSetSkillEnabled()`, and `useUpgradeSkill()`.
- Consumes: the backend response and mutation routes from Task 1.

- [ ] **Step 1: Write failing raw transport tests**

Create `skills.test.ts` with literal fetch assertions for:

```ts
expect(fetchMock).toHaveBeenCalledWith(
  '/v1/admin/skills?profile=default',
  expect.objectContaining({ headers: expect.any(Headers) }),
)
expect(fetchMock.mock.calls[0]?.[0]).not.toContain('memory-only-token')
expect(fetchMock.mock.calls[0]?.[1]?.body).toBe(zipFile)
expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Authorization'))
  .toBe('Bearer memory-only-token')
```

Cover exact endpoint encoding with a Skill name/digest/profile containing allowed `-` and `_` characters:

```text
/v1/admin/skills/safe-skill/digest_1/enable?profile=profile_1
/v1/admin/skills/safe-skill/upgrade?profile=profile_1
```

Assert install and upgrade use the `File` as the raw body and do not create JSON or base64 payloads.

- [ ] **Step 2: Run transport tests and verify RED**

Run:

```bash
npm --prefix web run test -- --run src/entities/skill/api/skills.test.ts
```

Expected: FAIL because the Skill entity module does not exist.

- [ ] **Step 3: Implement typed transport and query keys**

Use these types:

```ts
export type ReferenceSkill = { name: string; description: string }

export type InstalledSkillVersion = {
  id: string
  name: string
  digest: string
  version: string
  description: string
  created_at: string
  enabled: boolean
  assignment_id: string | null
}

export type SkillManagement = {
  profile: string
  reference: ReferenceSkill[]
  installed: InstalledSkillVersion[]
}
```

Define keys without credentials:

```ts
export const skillKeys = {
  all: ['admin', 'skills'] as const,
  management: (profile: string) => [...skillKeys.all, 'management', profile] as const,
}
```

Each transport function delegates to `apiRequest`, passes the token in options, encodes path/query values with `encodeURIComponent`, and passes `body: file` for ZIP routes. Do not set multipart form data. `installSkill` returns `{name, digest, version}`; assignment mutations return `{id, installed_skill_id, profile, enabled}`.

- [ ] **Step 4: Make transport tests GREEN**

Run:

```bash
npm --prefix web run test -- --run src/entities/skill/api/skills.test.ts
```

Expected: all transport tests pass.

- [ ] **Step 5: Write failing hook lifecycle tests**

Create `useSkillAdministration.test.tsx` with a `QueryClientProvider` and the real auth store. Cover:

- The management query key equals `skillKeys.management('default')` and contains no token.
- Replacing actor A's token with actor B clears actor A data before B's pending request resolves.
- Every successful Skill mutation awaits `queryClient.invalidateQueries({queryKey: skillKeys.all})`.
- Cluster/model query data remains present after a Skill mutation.
- `isPending` remains true until the Skill invalidation promise resolves.

Do not assert that a mock hook exists; render a small consumer and assert its observable pending/data state plus real QueryClient cache contents.

- [ ] **Step 6: Run hook tests and verify RED**

Run:

```bash
npm --prefix web run test -- --run src/features/skill-administration/api/useSkillAdministration.test.tsx
```

Expected: FAIL because the hooks do not exist.

- [ ] **Step 7: Implement TanStack Query hooks**

Use TanStack Query 5.90.3's documented behavior: return the invalidation Promise from `onSuccess` so `isPending` remains true until active Skill queries refetch.

```ts
const invalidateSkills = () => client.invalidateQueries({ queryKey: skillKeys.all })

return useMutation({
  mutationFn: async (variables) => {
    const token = useAuthStore.getState().token
    if (!token) throw new Error('Bearer token required')
    return mutationTransport(token, variables)
  },
  onSuccess: invalidateSkills,
})
```

`useSkillManagement(profile)` may select the current token to enable/refresh the query, but the token must not be included in the key. Keep mutation retry disabled through the shared QueryClient defaults.

- [ ] **Step 8: Update existing admin response fixtures**

Change `web/src/app/router.test.tsx` and the existing `AdminPage.test.tsx` fetch fixtures from an array to:

```ts
{
  profile: 'default',
  reference: [{ name: 'triage', description: 'Triage incidents' }],
  installed: [],
}
```

Preserve the actor replacement regression; actor A's Skill data must disappear before actor B's pending response renders.

- [ ] **Step 9: Make entity/hook/admin compatibility tests GREEN and commit**

Run:

```bash
npm --prefix web run test -- --run src/entities/skill src/features/skill-administration/api src/app/router.test.tsx src/pages/admin/AdminPage.test.tsx
npm --prefix web run typecheck
npm --prefix web run lint
```

Expected: all commands pass without warnings.

Commit:

```bash
git add web/src/entities/skill web/src/features/skill-administration/api web/src/app/router.test.tsx web/src/pages/admin/AdminPage.test.tsx
git commit -m "feat: add skill administration client"
```

---

### Task 3: Build the formal `/admin` Skill management workflow

**Files:**
- Create: `web/src/entities/skill/ui/SkillVersionTable.tsx`
- Create: `web/src/entities/skill/ui/SkillVersionTable.test.tsx`
- Create: `web/src/features/skill-administration/ui/SkillPackageDrawer.tsx`
- Create: `web/src/features/skill-administration/ui/SkillPackageDrawer.test.tsx`
- Create: `web/src/features/skill-administration/ui/SkillAdministration.tsx`
- Create: `web/src/features/skill-administration/ui/SkillAdministration.test.tsx`
- Modify: `web/src/pages/admin/AdminPage.tsx`
- Modify: `web/src/pages/admin/AdminPage.test.tsx`

**Interfaces:**
- Produces: `<SkillAdministration />`, the only Skill management interface consumed by `AdminPage`.
- Consumes: Task 2 hooks and types.
- Preserves: existing Clusters and Models cards, administrator guard, route, shell, and memory-only authentication behavior.

- [ ] **Step 1: Write failing table behavior tests**

Test `SkillVersionTable` with literal rows and assert:

- Name, description, abbreviated version/digest, installed time, and textual Enabled/Disabled status render.
- Enabled rows expose Disable and Upgrade; disabled rows expose Enable and Upgrade.
- Pending row actions are disabled and expose an accessible busy state.
- Empty installed versions render “No organization Skills installed”.
- Script-shaped descriptions render as inert text and create no `<script>` element.

- [ ] **Step 2: Run table tests and verify RED**

Run:

```bash
npm --prefix web run test -- --run src/entities/skill/ui/SkillVersionTable.test.tsx
```

Expected: FAIL because the table does not exist.

- [ ] **Step 3: Implement the Skill version table**

Use an Ant Design `Table<InstalledSkillVersion>` with `rowKey="id"`, `scroll={{x: 880}}`, text-plus-color status tags, and explicit action button names such as `Enable safe version abcdef12`. Display the first eight digest characters but retain the full digest in a native `title` attribute. The entity table receives callbacks and pending IDs; it performs no API calls and owns no auth state.

- [ ] **Step 4: Write failing package Drawer tests**

Cover both modes and exact client validation:

```ts
const tooLarge = new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'safe.zip')
const exactLimit = new File([new Uint8Array(2 * 1024 * 1024)], 'safe.zip')
```

Assert missing, empty, `.txt`, and `tooLarge` files do not call submit; `exactLimit` is accepted. Assert a failed submit keeps the Drawer and file selected, while success/close/mode replacement clears it. Upgrade mode renders the immutable Skill name and cannot edit it.

- [ ] **Step 5: Run Drawer tests and verify RED**

Run:

```bash
npm --prefix web run test -- --run src/features/skill-administration/ui/SkillPackageDrawer.test.tsx
```

Expected: FAIL because the Drawer does not exist.

- [ ] **Step 6: Implement the controlled package Drawer**

Use Ant Design `Drawer`, `Upload.Dragger` with `beforeUpload={() => false}`, `maxCount={1}`, and one local `File | null`. Validate filename case-insensitively with `.endsWith('.zip')`, `file.size > 0`, and `file.size <= 2 * 1024 * 1024`. Pass the original `File` to `onSubmit`; never use `FileReader`, base64, object URLs, or persistent state.

Expose this controlled interface:

```ts
type SkillPackageDrawerProps = {
  mode: 'install' | 'upgrade'
  skillName?: string
  open: boolean
  pending: boolean
  error: string | null
  onClose(): void
  onSubmit(file: File): Promise<void>
}
```

- [ ] **Step 7: Write failing integrated feature tests**

Test `SkillAdministration` through real hooks plus MSW/fetch fixtures:

- Initial profile is `default` and the GET URL contains only the encoded profile, never the token.
- Reference Skills are visibly read-only.
- Changing profile removes the prior profile rows while the new request is pending.
- Install opens the Drawer, uploads raw ZIP, closes on success, shows a success message, and renders the refetched version disabled.
- Enable/disable sends the selected profile and refreshes only Skill data.
- Upgrade opens for the selected name, holds the row pending, and after refetch shows the new version enabled.
- A server error remains visible in the Drawer with the file retained.
- Token replacement removes prior organization Skill rows before the replacement request resolves.

- [ ] **Step 8: Run integrated feature tests and verify RED**

Run:

```bash
npm --prefix web run test -- --run src/features/skill-administration/ui/SkillAdministration.test.tsx
```

Expected: FAIL because the feature orchestration does not exist.

- [ ] **Step 9: Implement SkillAdministration and integrate AdminPage**

The feature owns `profile`, Drawer mode/name, and selected file lifecycle. Use one validated Ant Design `Input` for the profile; trim it, require the exact identifier pattern before issuing a request, and do not persist it. Render the reference list in a small read-only card and pass installed versions to `SkillVersionTable`.

Map mutation errors through:

```ts
function errorText(error: unknown): string {
  return error instanceof Error && error.message.trim() ? error.message : 'Skill request failed'
}
```

After a successful install, enable/disable, or upgrade, use Ant Design App's message interface for a concise announcement. Do not duplicate response data into Zustand. Keep the Drawer open on error and close/reset only after the mutation and awaited Skill invalidation finish.

Replace only the old read-only Skills `CatalogCard` in `AdminPage` with `<SkillAdministration />`. Keep the page's administrator guard and Clusters/Models catalog queries unchanged. Update the page intro copy from “Read-only catalogs” to describe cluster/model catalogs plus Skill lifecycle management.

- [ ] **Step 10: Make all frontend tests GREEN**

Run:

```bash
npm --prefix web run test -- --run
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run build
```

Expected: every frontend command exits `0` without warnings or open handles.

- [ ] **Step 11: Run complete backend and repository gates**

Run:

```bash
uv run pytest -q
uv run mypy src
uv run ruff check .
uv run python -m compileall -q src tests
uv lock --check
docker compose config -q
git diff --check
```

Expected: every command exits `0`; all available pytest tests run; `.idea/` remains the only unrelated untracked path.

- [ ] **Step 12: Commit the formal UI**

```bash
git add web/src/entities/skill/ui web/src/features/skill-administration/ui web/src/pages/admin/AdminPage.tsx web/src/pages/admin/AdminPage.test.tsx
git commit -m "feat: manage agent skills in workbench"
```
