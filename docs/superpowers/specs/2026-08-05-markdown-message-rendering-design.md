# Markdown Message Rendering Design

**Status:** Approved

**Date:** 2026-08-05

## 1. Objective

Render conversation messages as GitHub-Flavored Markdown (GFM) with code-block syntax highlighting in the workspace chat. Both user and Agent messages go through the same renderer so the Agent's markdown-formatted replies display properly instead of as raw `**bold**`/list/table text. The renderer must never execute untrusted Agent output as HTML — the same XSS posture the rest of the workbench already enforces.

## 2. Selected Direction

Approach A: `react-markdown` + `remark-gfm` + `rehype-highlight`.

- `react-markdown` parses Markdown into React elements. Raw HTML in message text is escaped by default and dangerous URLs (`javascript:`, …) are rejected by its default `urlTransform` — no `dangerouslySetInnerHTML`, no separate sanitizer.
- `remark-gfm` adds tables, task lists, strikethrough, and autolinks.
- `rehype-highlight` (highlight.js) adds syntax-highlighting classes to fenced code blocks.
- Styling is applied per-node through `react-markdown`'s `components` map plus a small theme-aware CSS file for block-level elements (`pre`, `table`, `blockquote`, `a`).

## 3. Frontend Changes

### 3.1 New dependency set

- `react-markdown` (v10+, supports React 19)
- `remark-gfm`
- `rehype-highlight`
- `highlight.js` (for the highlight theme CSS)

### 3.2 New component: `web/src/shared/ui/MarkdownMessage.tsx`

Props: `{ text: string }`. Renders:

```tsx
<ReactMarkdown
  remarkPlugins={[remarkGfm]}
  rehypePlugins={[rehypeHighlight]}
  components={{ a, pre, code, table, blockquote, ... }}
>
  {text}
</ReactMarkdown>
```

- `components` map styles links with the theme primary color, code blocks with a monospace stack and background, tables with bordered rows, and blockquotes with a left rule.
- The component is memoized (`React.memo`) so re-parsing only happens when `text` actually changes (i.e., on each streamed delta, never on unrelated re-renders).

### 3.3 Message timeline: `web/src/pages/workspace/ui/MessageTimeline.tsx`

- Both user and Agent messages render via `MarkdownMessage`.
- The Agent placeholder "Waiting for Agent…" is kept for empty Agent text.
- The author label (`You` / `Agent`) stays as plain `Typography.Text`.

### 3.4 Styling

- New `web/src/shared/ui/markdown.css` imported by `MarkdownMessage.tsx`.
- Scope rules to `.tianji-markdown` so they never leak into the rest of the app.
- Follows the existing antd theme via `var()`-free CSS values matched to `theme/tokens.ts`; inherits current light/dark mode from the page background (no new mode plumbing).

## 4. Security

- No `dangerouslySetInnerHTML` anywhere.
- Raw HTML in messages is escaped by `react-markdown` defaults — the renderer does not execute `<img onerror>`, `<script>`, etc.
- Dangerous link protocols are rejected by the default `urlTransform`.
- A regression test pins the escape behavior (see §5).

## 5. Testing

- `MarkdownMessage.test.tsx`:
  - `**bold**` and inline code render as styled elements, not literal text.
  - A GFM table renders as a `<table>`.
  - A fenced code block receives highlight.js classes.
  - Raw HTML (e.g. `<img src=x onerror=alert(1)>`) is escaped — no element with `onerror` exists and the text is visible as text.
- Existing suites must stay green: `npm run typecheck`, `npm run lint`, `vitest run`.

## 6. Non-Goals

- No new markdown input/editor in the composer — the input box remains plain text.
- No custom LaTeX/emoji plugins, no `rehype-katex`/`rehype-emoji`.
- No change to the backend: message text stays as-is on the wire and in storage.
