# Task 14 implementation evidence

## Scope

Implemented administrator-managed content-addressed Agent Skill ZIP installation, profile assignment enable/disable/upgrade routes, and the three reference Skills. `.idea/` remains untracked and untouched.

## TDD evidence

- RED package service: `uv run pytest tests/unit/skills/test_package_service.py tests/unit/skills/test_reference_skills.py -v` initially failed with `ModuleNotFoundError: No module named 'tianji_ops_agent.skills.service'`.
- RED workload-health, change-correlation, and resource-usage activation/negative fixtures each failed because the respective Skill directory did not exist; each passed immediately after only that Skill and its evidence/report contract were added (7, 4, and 5 tests respectively).
- RED admin API: 2 failures because `AdminRouteServices` had no `skill_service`; GREEN: 2 passed after administrator-only routes were registered.
- RED upgrade isolation: mismatch raised `TypeError` and returned `200`; GREEN after path-name validation and same-Skill-only assignment switching.
- RED idempotent audit: duplicate install emitted one audit event; GREEN after every install action records Actor, prior/new digest, and timestamp.

## Context7 / FastAPI facts

Resolved `FastAPI` as `/websites/fastapi_tiangolo` (official/high reputation). Official docs state `UploadFile.read()` is asynchronous, `File` defines multipart uploads, and multipart parameters cannot be combined with JSON bodies. The endpoints accept an authenticated raw ZIP request body and use FastAPI `Request` plus `Depends(require_admin)`.

## Security and behavior

- Enforces 2 MiB archive, 200-entry, 16 MiB uncompressed, and 100:1 compression-ratio limits.
- Rejects absolute/parent/backslash/NUL paths, symlinks, special/device files, duplicate/colliding paths, archive bombs, multiple top-level roots, missing `SKILL.md`, unsafe identifiers, and unknown tools.
- Extracts to a temporary directory, validates through `SkillRegistry`, hashes deterministic content, and atomically installs under `data/skills/{org}/{skill}/{digest}`.
- Immutable digest installs are idempotent; a concurrent persisted version is retained and failed persistence removes only newly created untracked content.
- Upgrade checks URL/manifest name agreement and retains other Skill assignments. Enable/disable retain installed content. Audit uses the existing append-only event repository.

## Verification

- Focused: `uv run pytest tests/unit/skills/test_package_service.py tests/unit/skills/test_reference_skills.py tests/integration/api/test_skill_admin.py -v` — `14 passed in 0.74s`.
- Full: `uv run pytest -q` — `616 passed, 3 skipped in 9.42s`.
- `uv run mypy src` — `Success: no issues found in 55 source files`.
- `uv run ruff check .` — `All checks passed!`.
- `uv run python -m compileall -q src tests`, `uv lock --check`, `docker compose config -q`, and `git diff --check` all exited 0 (`uv lock --check`: `Resolved 94 packages in 3ms`).

## Files

`.gitignore`; `src/tianji_ops_agent/api/app.py`; `src/tianji_ops_agent/api/routes_admin.py`; `src/tianji_ops_agent/skills/{__init__,registry,service}.py`; `src/tianji_ops_agent/tools/registry.py`; `skills/{workload-health,change-correlation,resource-usage}/`; `tests/unit/skills/{test_package_service,test_reference_skills}.py`; `tests/integration/api/test_skill_admin.py`.

## Self-review / concerns

Reviewed name/path binding, assignment isolation, audit digest values, rollback cleanup, and app composition. No blocking concern. Existing Task 10 transaction semantics remain the persistence boundary for production repositories; focused tests exercise service-visible behavior.

## Task 14 fix round 1

### RED/GREEN evidence

- RED: `tests/unit/skills/test_enabled_resolver.py` failed to import `RepositorySkillResolver`; GREEN: repository-backed resolution now includes only enabled exact organization/profile immutable paths and rejects a malicious persisted content root.
- Archive digest/path regressions cover fixed-width file lengths, case-folded paths, and NFC/NFD collisions. Upload regression covers early 413 based on declared content length.

### Context7

FastAPI `/websites/fastapi_tiangolo` documents `Request.stream()` as an asynchronous body-chunk generator. The admin reader validates `Content-Length` before streaming and keeps a running 2 MiB bound while consuming chunks. `HTTP_413_CONTENT_TOO_LARGE` is used to avoid Starlette's deprecated 413 constant.

### Verification

- Focused resolver/package/API: `14 passed in 1.06s`.
- Runtime/chat focused: `35 passed in 0.80s`.
- Full: `uv run pytest -q` — `621 passed, 3 skipped in 9.90s`.
- `uv run mypy src`, `uv run ruff check .`, `uv run python -m compileall -q src tests`, `uv lock --check`, `docker compose config -q`, and `git diff --check` exited 0.

### Previously remaining concern (historical; resolved below)

At this point in the fix history, the install/upgrade repository transaction and failure-injection work specified in fix round 1 remained incomplete. In particular, upgrade still needed a single repository transaction spanning staged version persistence, assignment switch, and audit append; the completion evidence is recorded below.

### Atomicity follow-up

- `install_zip` now validates/extracts into a temporary tree, then persists the immutable record and its audit event inside one repository transaction. On a failed transaction it compensates only content created by this invocation and preserves a concurrent persisted winner.
- `upgrade` now inspects and validates the manifest name before calling `install_zip`, so a mismatched URL/archive leaves no installed or audit residue.
- Verification after this follow-up: focused `35 passed in 1.09s`; full `621 passed, 3 skipped in 9.85s`; mypy/Ruff/compile/lock/Compose/diff all exited 0.
- Historical status at that point: upgrade had not yet been refactored into a single transaction covering installed persistence, assignment switch, and audit; comprehensive fault-injection and PostgreSQL rollback tests were still required.

### Atomicity completion

#### Implementation

- `SkillService.upgrade` no longer calls public `install_zip`. Both public operations use an internal prepared-package context that validates Actor, organization, profile, path name, archive structure, manifest name, tools, and digest before any durable effect.
- One `repositories.transaction()` attempt now resolves or adds the immutable installed version, disables the prior enabled assignment for the same Skill name, adds or re-enables the target assignment, and appends exactly one `upgrade` audit containing the previous and new digest.
- Installed-version unique conflicts use a bounded two-attempt loop. A same-digest winner is resolved in a fresh transaction, after which the complete assignment switch and audit are performed; the loser never returns partial success from the failed transaction.
- Filesystem compensation tracks only content created by the current invocation. After rollback it removes that tree only after a fresh repository read verifies that no committed same-digest winner owns it; pre-existing content and concurrent winners are retained.
- The unit repository fake now snapshots installed versions, assignments, and audit events per transaction and publishes them only on successful context exit, matching the rollback contract exercised through the production PostgreSQL adapter.

#### TDD evidence

- RED fault injection: `uv run pytest tests/unit/skills/test_package_service.py::test_upgrade_rolls_back_version_assignment_audit_and_new_content_on_transaction_failure tests/unit/skills/test_package_service.py::test_upgrade_rolls_back_when_reenabling_an_existing_target_assignment_fails tests/unit/skills/test_package_service.py::test_upgrade_uses_the_prepared_internal_package_path_not_public_install tests/unit/skills/test_package_service.py::test_upgrade_retries_a_same_digest_winner_in_a_fresh_transaction -q` — `6 failed, 1 passed`. Failures showed committed v2 records after old-assignment update, new-assignment add, and upgrade-audit faults; a disabled target update left the old assignment disabled; public `install_zip` was invoked; and the same-digest conflict did not start a fresh transaction.
- RED PostgreSQL: `uv run pytest tests/integration/test_postgres_repositories.py::test_skill_service_upgrade_rolls_back_all_writes_when_its_audit_append_fails -q` — `1 failed`; the failed upgrade audit left the v2 digest in `installed_skills`.
- GREEN unit atomicity: `uv run pytest tests/unit/skills/test_package_service.py -q` — `17 passed in 0.21s`. Coverage includes installed add, old assignment update, new assignment add, existing-target update, upgrade audit append, mismatched archive residue, unsafe profile prevalidation, exact audit digests, and same-digest fresh-transaction retry.
- GREEN PostgreSQL rollback: `uv run pytest tests/integration/test_postgres_repositories.py::test_skill_service_upgrade_rolls_back_all_writes_when_its_audit_append_fails -q` — `1 passed in 0.25s`; version, assignment, audit, and filesystem views remain at v1 after the injected fault.

#### Verification

- Task 14 focused package/resolver/runtime/reference/API/PostgreSQL suite: `uv run pytest tests/unit/skills/test_package_service.py tests/unit/skills/test_enabled_resolver.py tests/unit/skills/test_reference_skills.py tests/unit/agent/test_runtime_chat.py tests/integration/api/test_skill_admin.py tests/integration/test_postgres_repositories.py::test_skill_service_upgrade_rolls_back_all_writes_when_its_audit_append_fails -q` — `44 passed in 1.14s`.
- Full: `uv run pytest -q` — `630 passed, 3 skipped in 10.04s`.
- `uv run mypy src` — `Success: no issues found in 55 source files`.
- `uv run ruff check .` — `All checks passed!`.
- `uv run python -m compileall -q src tests` exited 0 with no output.
- `uv lock --check` — `Resolved 94 packages in 13ms`.
- `docker compose config -q` exited 0 with no output.
- `git diff --check` exited 0 with no output; `.idea/` remained untracked and untouched.

### Atomicity review follow-up

#### Concurrency and repository-seam hardening

- Upgrade transactions now acquire a transaction-bound assignment lock for `(organization, profile, Skill name)` before the content lock for `(organization, Skill name, digest)`. PostgreSQL uses `pg_advisory_xact_lock(hashtextextended(key, 0))`; the in-memory transaction fake uses the same lock ordering and refreshes its snapshot after a wait to model PostgreSQL `READ COMMITTED` visibility.
- Filesystem compensation opens a fresh transaction, acquires the same digest lock, and checks for a committed winner only after any in-flight owner has completed. It removes content created by the failed invocation only when no installed-version record owns that digest.
- Atomic directory installation treats a generic rename `OSError` as concurrent reuse only when the destination is now a directory, covering platform `ENOTEMPTY` races without hiding unrelated filesystem errors.
- `SkillService` no longer imports or catches psycopg exceptions. The PostgreSQL installed-skill adapter translates only `installed_skills_organization_id_name_digest_key` violations into the semantic `InstalledSkillDigestConflict`; unrelated uniqueness failures propagate unchanged.

#### Additional TDD evidence

- RED directory race: `uv run pytest tests/unit/skills/test_package_service.py::test_install_treats_a_concurrent_nonempty_destination_rename_as_reuse -q` failed with the simulated generic `OSError` before `_install_atomically` recognized a concurrently-created destination directory.
- RED different-digest concurrency: `uv run pytest tests/integration/test_postgres_repositories.py::test_concurrent_skill_upgrades_serialize_one_enabled_version_per_name -q` failed because both concurrent upgrades committed enabled assignments for the same `(organization, profile, Skill name)`.
- RED in-flight winner: `uv run pytest tests/unit/skills/test_package_service.py::test_failed_upgrade_preserves_an_in_flight_same_digest_winner_content -q` failed because compensation deleted content before the waiting same-digest winner committed.
- RED repository seam: the semantic-conflict unit test/import failed before `InstalledSkillDigestConflict` existed and the service still depended directly on psycopg `UniqueViolation`.
- GREEN targeted races: `uv run pytest tests/unit/skills/test_package_service.py::test_upgrade_retries_a_same_digest_winner_in_a_fresh_transaction tests/unit/skills/test_package_service.py::test_install_treats_a_concurrent_nonempty_destination_rename_as_reuse tests/unit/skills/test_package_service.py::test_failed_upgrade_preserves_an_in_flight_same_digest_winner_content -q -x` — `3 passed in 0.16s`.
- GREEN package plus PostgreSQL atomicity: `uv run pytest tests/unit/skills/test_package_service.py tests/integration/test_postgres_repositories.py::test_skill_service_upgrade_rolls_back_all_writes_when_its_audit_append_fails tests/integration/test_postgres_repositories.py::test_concurrent_skill_upgrades_serialize_one_enabled_version_per_name -q` — `21 passed in 0.35s`.

#### Final verification after review fixes

- Task 14 focused package/resolver/runtime/reference/API/PostgreSQL suite: `uv run pytest tests/unit/skills/test_package_service.py tests/unit/skills/test_enabled_resolver.py tests/unit/skills/test_reference_skills.py tests/unit/agent/test_runtime_chat.py tests/integration/api/test_skill_admin.py tests/integration/test_postgres_repositories.py::test_skill_service_upgrade_rolls_back_all_writes_when_its_audit_append_fails tests/integration/test_postgres_repositories.py::test_concurrent_skill_upgrades_serialize_one_enabled_version_per_name -q` — `47 passed in 1.12s`.
- Full: `uv run pytest -q` — `633 passed, 3 skipped in 9.63s`.
- `uv run mypy src` — `Success: no issues found in 55 source files`.
- `uv run ruff check .` — `All checks passed!`.
- `uv run python -m compileall -q src tests` exited 0 with no output.
- `uv lock --check` — `Resolved 94 packages in 3ms`.
- `docker compose config -q` exited 0 with no output.
- `git diff --check` exited 0 with no output; `.idea/` remained untracked and untouched.

#### Independent review after concurrency fixes

- Fresh scoped review against `c83051146d56a23dad15c4aa437cdf463b9cf10b`: no Critical or Important findings; readiness `yes`.
- The reviewer confirmed that different-digest upgrades serialize before assignment reads, compensation waits on the digest lock, rename races reuse only a directory destination, PostgreSQL-specific exceptions remain confined to the adapter, and lock ordering has no current cycle.
- Two non-blocking follow-ups were noted: preserve the original operation exception if the compensation check itself fails, and add direct PostgreSQL coverage for semantic digest-conflict translation versus unrelated uniqueness violations.

## Task 14 fix round 2: persisted Skill runtime discovery

### Root cause and documented boundary

- Context7 Deep Agents documentation for `/langchain-ai/deepagents` confirms that `SkillsMiddleware` treats every `skills` source as a *collection root*: it calls `backend.ls(source_path)`, keeps direct child directories, then downloads `<child>/SKILL.md`.
- `RepositorySkillResolver.enabled_roots` correctly restricted persisted paths to the enabled organization/profile immutable digest directory, but `DeepAgentRuntime` passed that directory directly as a source. Its direct child is `SKILL.md` (a file), not a Skill directory, so the middleware discovered zero persisted Skills.

### TDD evidence

- RED: `uv run pytest tests/unit/skills/test_enabled_resolver.py::test_enabled_persisted_skill_is_discoverable_only_for_its_exact_assignment -q` — failed with `{'reference'} == {'reference', 'safe'}`. The test exercised the real Deep Agents `_list_skills` discovery boundary across the resolver's exact org/profile selection: the enabled `safe` immutable version was absent while disabled, different-profile, and foreign versions were not part of the source set.
- GREEN: the finalized test invokes a real `create_deep_agent(...).astream(..., stream_mode="updates")` and asserts the actual `SkillsMiddleware.before_agent` metadata is exactly `{"reference", "safe"}`. It validates the production middleware boundary, not a mock.

### Design

- Reference Skill roots remain direct filesystem collection sources and retain their existing read-only route mounts.
- Each persisted immutable digest directory is mounted behind a fixed virtual aggregate source, `/tianji-enabled-skills/`. An inner `CompositeBackend` presents each selected directory as a direct child, so Deep Agents sees `<virtual child>/SKILL.md` exactly as documented.
- Only validated paths returned by `RepositorySkillResolver` enter that aggregate; disabled, cross-profile, and cross-organization records are never mounted. No symlinks or copies are used, and filesystem writes remain explicitly denied for both reference and virtual persisted sources.
- When a workspace backend exists, it is preserved as the outer default backend while the trusted Skill routes are overlaid, so Skill discovery no longer disappears in workspace-backed runs.

### Verification

- Focused resolver/runtime/package/reference/API/PostgreSQL suite: `48 passed in 1.11s`.
- Full: `uv run pytest -q` — `634 passed, 3 skipped in 9.26s`.
- `uv run mypy src` — `Success: no issues found in 55 source files`.
- `uv run ruff check .` — `All checks passed!`.
- `uv run python -m compileall -q src tests`, `uv lock --check` (`Resolved 94 packages in 12ms`), `docker compose config -q`, and `git diff --check` all exited 0.
