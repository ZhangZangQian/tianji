# Workspace Scope Layout Polish Design

## Goal

Make the editable workspace target selector visually ordered and compact without changing its existing behavior. Environment, clusters, and namespaces should read as one form, align predictably, and remain easy to scan at desktop, tablet, and mobile widths.

## Current Problem

The editable selector uses a two-column outer grid with a nested two-column scope grid. Each field is itself a stretching grid. When validation or namespace guidance wraps to multiple lines, the nested grid distributes the extra height across rows, so the cluster and namespace controls no longer share a baseline. The vertical divider and extra `Scope` group label also make three related inputs appear to belong to separate surfaces.

## Approved Direction

Use one card-like editable form surface with three peer fields:

- Environment
- Clusters
- Namespaces

Remove the editable-only `Scope` group label and nested visual divider. The individual field labels already communicate the structure, so an additional group heading adds hierarchy without adding meaning.

The locked conversation summary remains semantic read-only content and retains its compact description-list presentation.

## Desktop Layout

At wide workbench widths, render the editable form as a three-column grid:

```text
Environment          Clusters                    Namespaces
[ select           ] [ multi-select            ] [ multi-select          ]
validation/help      validation/help              validation/help
```

The columns use proportional minimum widths so clusters and namespaces have slightly more room than environment. All field containers align to the start and use a vertical flex layout. Labels, controls, and hints therefore keep the same order and spacing regardless of hint length.

The surface uses:

- a subtle panel background;
- one hairline border and the existing large radius;
- 16px internal padding and 16px column gaps;
- 4px label-to-control spacing and 8px control-to-hint spacing;
- body/control typography for labels;
- no internal vertical divider.

## Responsive Layout

- Above 1100px: three columns in one row.
- From 621px through 1100px: Environment spans the full first row; Clusters and Namespaces share the second row.
- At 620px and below: one column, preserving Environment → Clusters → Namespaces order.

Hints may wrap naturally, but wrapping must not reposition sibling controls.

## Component Changes

Flatten the editable markup in `WorkspaceScopeSelector` so all three fields are direct children of the editable context surface. Remove the editable-only scope wrapper and group label. Keep the existing controlled values, catalog filtering, validation states, loading/error handling, and locked rendering unchanged.

The catalog error alert remains a full-width grid item below the fields.

## Accessibility

- Keep visible labels and existing accessible names.
- Preserve text-based required and mutation guidance.
- Keep logical DOM and keyboard order Environment → Clusters → Namespaces.
- Do not rely on card borders or color to convey validation state.

## Testing and Verification

- Update component tests to assert the three peer field structure and absence of the redundant editable `Scope` label.
- Keep all existing selector behavior tests green.
- Run frontend tests, type checking, linting, and production build.
- Inspect wide, intermediate, and 390px browser screenshots.
- Confirm field controls share a top baseline on desktop and remain ordered at narrower breakpoints.

## Non-Goals

- No changes to target catalog data or authorization.
- No changes to required/optional scope rules.
- No changes to conversation creation, locking, or reset behavior.
- No redesign of the workbench header, conversation timeline, or composer.
