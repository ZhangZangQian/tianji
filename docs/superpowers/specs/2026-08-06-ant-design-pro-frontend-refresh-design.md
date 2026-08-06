# Ant Design Pro Frontend Refresh Design

**Status:** Proposed for user review

**Date:** 2026-08-06

## 1. Objective

Refresh the Tianji frontend with the visual structure and interaction conventions of Ant Design Pro while preserving the existing workbench domain behavior, React Router routes, server-state boundaries, SSE flow, approval safety, internationalization, and tests.

The result should look and behave like an Ant Design Pro operations console rather than a bespoke prototype.

## 2. Integration Decision

Use `@ant-design/pro-components` inside the existing React 19 + Vite application.

Do not copy the full `ant-design-pro` repository or migrate the application to Umi. The repository is a complete application scaffold with opinions about routing, build configuration, access control, generated examples, and runtime configuration. Tianji already owns those responsibilities.

The integration therefore adopts the reusable Pro Components layer:

- `ProLayout` for the global application frame.
- `PageContainer` for standard route pages where a title, breadcrumb, actions, and content padding are appropriate.
- `ProCard` only for genuine grouped operational content.
- Existing Ant Design components for controls, feedback, forms, tables, tags, drawers, and empty states.

Current documentation was verified through Context7 against `/ant-design/ant-design-pro` and `/ant-design/pro-components`.

## 3. Application Shell

Replace the custom `Layout.Sider`, `PrimaryNavigation`, and standalone header composition with `ProLayout`.

Selected configuration:

- `layout="side"`
- light navigation
- fluid content width
- fixed header
- fixed sidebar
- 208-224 px expanded sidebar
- compact collapsed sidebar
- Ant Design blue as the primary action color
- 6 px control radius and 8 px panel radius
- route-aware menu selection driven by React Router location

The ProLayout route model contains Workspace, Sessions, Operations, Approvals, Incidents, and Administration. `menuItemRender` navigates with React Router instead of full-page links. Route content remains rendered by the existing nested `Outlet`.

The header uses ProLayout extension points for:

- API/SSE connection status
- locale switch
- authenticated operator summary
- compact utility actions

The Tianji name and mark remain as product identity, but custom decorative navigation chrome is removed.

## 4. Page Structure

Standard pages use `PageContainer` so titles, breadcrumbs, descriptions, and actions follow Ant Design Pro conventions.

Workspace is treated as a full-width operational surface:

- ProLayout supplies navigation, header, and responsive shell.
- A compact PageContainer-style header identifies the Agent workspace.
- The current Run deck remains the first content block.
- Conversation timeline remains the primary flexible column.
- Run context remains the secondary rail on desktop.
- The context rail moves below or into a drawer at narrower breakpoints.
- The message composer remains visually attached to the conversation flow.

Do not place the entire Workspace inside a decorative card. Pro cards are reserved for the Run summary, tool results, approvals, and meaningful data groups.

## 5. Visual System

Follow Ant Design Pro defaults first and customize only Tianji semantics:

- Primary actions and selected navigation: Ant Design blue.
- Success: green.
- Waiting approval and elevated risk: orange.
- Failure and destructive outcomes: red.
- Backgrounds: Ant Design neutral layout and container surfaces.
- UI text: system font stack.
- Monospace: Run IDs, timestamps, commands, structured tool data, and evidence identifiers only.
- Borders: structural separators and interactive boundaries only.
- Shadows: drawers, dropdowns, modals, and other elevated surfaces only.
- Motion: Ant Design component motion; no ambient decorative animation.

Existing mission-log styling is retired where it conflicts with Pro defaults. Operational semantics such as approval emphasis, evidence safety, and run-state distinction remain.

## 6. Component Mapping

| Existing area | Ant Design Pro direction |
| --- | --- |
| `AppShell` | `ProLayout` |
| `PrimaryNavigation` | ProLayout route menu |
| `AppHeader` | ProLayout header actions and avatar |
| Milestone route shells | `PageContainer` + Ant Design `Empty` |
| Workspace run summary | compact `ProCard` or bordered section |
| Run context rail | stacked compact `ProCard` sections |
| Tool call result | collapsible bordered `ProCard` |
| Approval gate | Ant Design `Alert`/card composition with explicit actions |
| Admin sections | `PageContainer`, `ProCard`, existing tables and drawers |

No domain reducer, query key, transport, SSE, security, or approval mutation contract changes are required.

## 7. Responsive Behavior

- Desktop: fixed ProLayout sidebar, fixed header, two-column Workspace.
- Tablet: collapsible sidebar and narrower context rail.
- Mobile: collapsed navigation, single-column Workspace, Run context available after the primary content or through a drawer.
- Controls retain stable heights and labels wrap without overlapping.
- Workspace keeps the conversation and composer visible before secondary telemetry.

## 8. Accessibility and Security

- Preserve semantic buttons and links.
- Preserve visible keyboard focus.
- Preserve live-region behavior for run connection state.
- Continue rendering untrusted message and tool content as safe React content.
- Continue restricting evidence links to the existing safe scheme.
- Keep bearer tokens in memory only.
- Use icons together with text or accessible labels where meaning is not universally obvious.
- Do not rely on color alone for run or approval status.

## 9. Testing and Verification

Update focused tests for:

- route selection and React Router navigation through ProLayout
- collapsed navigation behavior
- locale and authentication controls in the Pro header
- Workspace rendering inside the new shell
- responsive layout class/state behavior
- existing approval, evidence, Markdown, SSE, and security behavior

Verification gates:

```bash
npm --prefix web run typecheck
npm --prefix web run lint
npm --prefix web run test -- --run
npm --prefix web run build
```

After automated checks, run the Vite development server and visually verify desktop and mobile layouts in a real browser.

