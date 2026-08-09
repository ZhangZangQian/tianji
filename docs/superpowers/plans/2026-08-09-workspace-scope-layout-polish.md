# Workspace Scope Layout Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the misaligned nested workspace scope form with a compact, responsive three-field layout while preserving all existing target-selection behavior.

**Architecture:** Flatten the editable selector so Environment, Clusters, and Namespaces are peer grid items. CSS owns the three responsive arrangements and uses non-stretching vertical field stacks so wrapped hints never move sibling controls. Locked conversation rendering and all data/state logic remain unchanged.

**Tech Stack:** React 19, TypeScript, Ant Design 6, CSS, Vitest, Testing Library, Vite

## Global Constraints

- Preserve environment, cluster, namespace, catalog, authorization, locking, and reset behavior.
- Editable keyboard and DOM order remains Environment → Clusters → Namespaces.
- Above 1100px use one three-column row.
- From 621px through 1100px Environment spans the first row and Clusters/Namespaces share the second row.
- At 620px and below use one column.
- Use the existing Tianji theme variables and the 4px spacing grid.
- Do not modify the workbench header, timeline, composer, backend API, or locked summary behavior.

---

### Task 1: Flatten and align the editable scope form

**Files:**
- Modify: `web/src/features/select-conversation-scope/ui/WorkspaceScopeSelector.tsx`
- Modify: `web/src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx`
- Modify: `web/src/app/theme/workbench.css`

**Interfaces:**
- Consumes: existing `WorkspaceScopeSelectorProps`, `ConversationScope`, `useWorkspaceTargets()`, localized workspace labels and hints.
- Produces: the unchanged `WorkspaceScopeSelector(props): JSX.Element` contract with three direct editable field children and a full-width error alert.

- [ ] **Step 1: Write the failing editable-structure regression test**

Add this test to `WorkspaceScopeSelector.test.tsx`:

```tsx
it('renders editable target fields as three peer columns without a nested scope group', async () => {
  useAuthStore.getState().setToken('memory-token')
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({
    environments: [{ name: 'prod' }],
    clusters: [{ external_id: 'cluster-a', name: 'Primary', environment: 'prod' }],
    namespaces: ['payments'],
    allow_custom_environment: false,
    allow_custom_namespaces: false,
  })))

  const { container } = render(<ScopeHarness />)

  await screen.findByRole('combobox', { name: 'Environment' })
  expect(container.querySelectorAll(
    '.tj-workspace-context--editable > .tj-workspace-context__field',
  )).toHaveLength(3)
  expect(container.querySelector('.tj-workspace-context__scope')).not.toBeInTheDocument()
  expect(screen.queryByText('Scope')).not.toBeInTheDocument()
})
```

- [ ] **Step 2: Run the regression test and verify RED**

Run:

```bash
cd web && npm test -- --run src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx -t 'three peer columns'
```

Expected: FAIL because the editable selector currently has one direct Environment field and a nested `.tj-workspace-context__scope` wrapper containing Clusters and Namespaces.

- [ ] **Step 3: Flatten the editable component markup**

In `WorkspaceScopeSelector.tsx`, keep the existing Environment field unchanged, then move the existing Clusters and Namespaces field blocks out of `.tj-workspace-context__scope` so all three fields are direct children of `.tj-workspace-context--editable`.

Remove this editable-only wrapper and label:

```tsx
<div className="tj-workspace-context__scope">
  <span className="tj-workspace-context__group-label">{t('workspace.scopeLabel')}</span>
</div>
```

After the edit, the direct child order of `.tj-workspace-context--editable` must be the Environment `.tj-workspace-context__field`, the Clusters `.tj-workspace-context__field`, the Namespaces `.tj-workspace-context__field`, and finally the conditional `.tj-workspace-context__error` alert.

Do not change handlers, disabled conditions, validation status, options, values, or hints.

- [ ] **Step 4: Replace nested-grid CSS with responsive peer-field layout**

Update the editable selectors in `workbench.css` to use:

```css
.tj-workspace-context--editable {
  position: relative;
  grid-template-columns:
    minmax(200px, 0.85fr)
    minmax(260px, 1.15fr)
    minmax(260px, 1.15fr);
  align-items: start;
  gap: 16px;
  padding: 16px;
  border: 1px solid var(--tianji-hair);
  border-radius: var(--tianji-r-lg);
  background: var(--tianji-panel);
}

.tj-workspace-context--editable > .tj-workspace-context__field {
  min-width: 0;
  padding: 0;
}

.tj-workspace-context__field {
  display: flex;
  flex-direction: column;
  align-self: start;
  gap: 4px;
}

.tj-workspace-context__hint {
  min-height: 16px;
  margin-top: 4px;
}
```

Delete editable rules for `.tj-workspace-context__scope`, `.tj-workspace-context__group-label`, and editable internal dividers. Keep locked `.tj-workspace-context` border and description-list rules unchanged.

Add the intermediate breakpoint:

```css
@media (max-width: 1100px) and (min-width: 621px) {
  .tj-workspace-context--editable {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .tj-workspace-context--editable > .tj-workspace-context__field:first-child {
    grid-column: 1 / -1;
  }
}
```

At the existing `max-width: 620px` breakpoint, set the editable surface to one column with 12px padding and 12px gap. Remove obsolete responsive rules for the nested scope wrapper.

- [ ] **Step 5: Run the selector tests and verify GREEN**

Run:

```bash
cd web && npm test -- --run src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx
```

Expected: all selector tests PASS, including filtering, namespace modes, guidance, locked summary, and the new peer-field structure.

- [ ] **Step 6: Run complete frontend automation**

Run:

```bash
cd web && npm test
cd web && npm run typecheck
cd web && npm run lint
cd web && npm run build
```

Expected: all commands exit 0.

- [ ] **Step 7: Perform browser visual QA**

Serve the workbench with an authorized mock target catalog and inspect:

1. Wide viewport around 1440px: three fields share one row and the control tops align.
2. Intermediate viewport around 900px: Environment occupies the first row; Clusters and Namespaces align on the second row.
3. Mobile viewport at 390px: fields form one ordered column with no overflow.
4. Long namespace guidance wraps below its own control without moving the Cluster control.
5. Locked state after a successful conversation still renders semantic read-only values.

Check browser console errors and compare the wide screenshot to the reported misaligned state.

- [ ] **Step 8: Commit the implementation**

```bash
git add \
  web/src/features/select-conversation-scope/ui/WorkspaceScopeSelector.tsx \
  web/src/features/select-conversation-scope/ui/WorkspaceScopeSelector.test.tsx \
  web/src/app/theme/workbench.css
git commit -m "fix: align workspace scope selector"
```
