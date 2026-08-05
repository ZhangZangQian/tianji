# Markdown Message Rendering Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render user and Agent conversation messages as GitHub-Flavored Markdown with code-block syntax highlighting in the workspace chat.

**Architecture:** A new shared `MarkdownMessage` component wraps `react-markdown` with `remark-gfm` + `rehype-highlight` and renders into a `.tianji-markdown` container styled by a scoped CSS file (links, code blocks, tables, blockquotes). `MessageTimeline` renders every message through it; an empty Agent message keeps the existing "Waiting for Agent…" placeholder. All styling is CSS-only — react-markdown's default elements are used as-is, so no `components` map and no `dangerouslySetInnerHTML`.

**Tech Stack:** React 19, TypeScript, Vite, Vitest + Testing Library, antd; `react-markdown@10.1.0`, `remark-gfm@4.0.1`, `rehype-highlight@7.0.2`, `highlight.js@11.11.1`.

## Global Constraints

- Pin exact dependency versions (repo pins exact versions, no `^`): `react-markdown@10.1.0`, `remark-gfm@4.0.1`, `rehype-highlight@7.0.2`, `highlight.js@11.11.1`.
- No `dangerouslySetInnerHTML` anywhere.
- Raw HTML in message text must be escaped (react-markdown default) — pinned by a regression test.
- All markdown styles are scoped under `.tianji-markdown`.
- Keep the "Waiting for Agent…" placeholder for empty Agent text.
- The composer stays a plain `Input.TextArea`; the backend and message wire format are unchanged.

---

### Task 1: MarkdownMessage component with tests

**Files:**
- Modify: `web/package.json` (add 4 dependencies)
- Create: `web/src/shared/ui/MarkdownMessage.tsx`
- Create: `web/src/shared/ui/markdown.css`
- Test: `web/src/shared/ui/MarkdownMessage.test.tsx`

**Interfaces:**
- Produces: `MarkdownMessage` (named export) — `function MarkdownMessage({ text }: { text: string }): JSX.Element`, memoized via `React.memo`. Later tasks import it as `import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'`.

- [ ] **Step 1: Install dependencies**

Run: `cd web && npm install react-markdown@10.1.0 remark-gfm@4.0.1 rehype-highlight@7.0.2 highlight.js@11.11.1`

Expected: `package.json` gains the four exact-version entries under `dependencies`.

- [ ] **Step 2: Write the failing test**

Create `web/src/shared/ui/MarkdownMessage.test.tsx`:

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { MarkdownMessage } from './MarkdownMessage'

describe('MarkdownMessage', () => {
  it('renders bold and inline code as elements', () => {
    render(<MarkdownMessage text={'**deploy** and `kubectl get pods`'} />)
    const strong = screen.getByText('deploy').closest('strong')
    expect(strong).not.toBeNull()
    const code = screen.getByText('kubectl get pods').closest('code')
    expect(code).not.toBeNull()
  })

  it('renders a GFM table', () => {
    render(<MarkdownMessage text={'| A | B |\n|---|---|\n| 1 | 2 |'} />)
    expect(document.querySelector('table')).not.toBeNull()
    expect(document.querySelector('tbody')?.textContent).toContain('1')
  })

  it('renders GFM task lists', () => {
    render(<MarkdownMessage text={'- [x] done\n- [ ] todo'} />)
    expect(document.querySelector('input[type="checkbox"]')).not.toBeNull()
  })

  it('adds highlight.js classes to fenced code blocks', () => {
    render(<MarkdownMessage text={'```js\nconsole.log("hi")\n```'} />)
    const highlighted = document.querySelector('code.hljs')
    expect(highlighted).not.toBeNull()
    expect(highlighted?.textContent).toContain('console.log')
  })

  it('escapes raw HTML instead of executing it', () => {
    render(<MarkdownMessage text={'<img src=x onerror="alert(1)">'} />)
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('[onerror]')).toBeNull()
    expect(screen.getByText(/<img src=x onerror="alert\(1\)">/)).not.toBeNull()
  })
})
```

- [ ] **Step 3: Run the test to verify it fails**

Run: `cd web && npx vitest run src/shared/ui/MarkdownMessage.test.tsx`

Expected: FAIL with `Cannot find module './MarkdownMessage'` (component not created yet).

- [ ] **Step 4: Implement the component and styles**

Create `web/src/shared/ui/MarkdownMessage.tsx`:

```tsx
import { memo } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'

import './markdown.css'
import 'highlight.js/styles/github.css'

export const MarkdownMessage = memo(function MarkdownMessage({ text }: { text: string }) {
  return (
    <div className="tianji-markdown">
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}>
        {text}
      </ReactMarkdown>
    </div>
  )
})
```

Create `web/src/shared/ui/markdown.css`:

```css
.tianji-markdown {
  white-space: pre-wrap;
  word-break: break-word;
}

.tianji-markdown > :first-child {
  margin-top: 0;
}

.tianji-markdown > :last-child {
  margin-bottom: 0;
}

.tianji-markdown a {
  color: #155eef;
  text-decoration: none;
}

.tianji-markdown a:hover {
  text-decoration: underline;
}

.tianji-markdown code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.9em;
  background: rgba(127, 127, 127, 0.12);
  border-radius: 4px;
  padding: 0.1em 0.3em;
}

.tianji-markdown pre {
  white-space: pre;
  overflow-x: auto;
  background: rgba(127, 127, 127, 0.12);
  border-radius: 6px;
  padding: 10px 12px;
}

.tianji-markdown pre code {
  background: transparent;
  padding: 0;
}

.tianji-markdown table {
  border-collapse: collapse;
  width: 100%;
}

.tianji-markdown th,
.tianji-markdown td {
  border: 1px solid rgba(127, 127, 127, 0.35);
  padding: 6px 10px;
}

.tianji-markdown blockquote {
  border-left: 3px solid rgba(127, 127, 127, 0.4);
  margin: 0;
  padding-left: 12px;
  opacity: 0.9;
}

.tianji-markdown ul,
.tianji-markdown ol {
  padding-left: 22px;
}

.tianji-markdown img {
  max-width: 100%;
}
```

- [ ] **Step 5: Run the test to verify it passes**

Run: `cd web && npx vitest run src/shared/ui/MarkdownMessage.test.tsx`

Expected: PASS (5 tests).

- [ ] **Step 6: Commit**

```bash
git add web/package.json web/package-lock.json web/src/shared/ui/MarkdownMessage.tsx web/src/shared/ui/markdown.css web/src/shared/ui/MarkdownMessage.test.tsx
git commit -m "feat: render messages as GitHub-Flavored Markdown with code highlighting"
```

---

### Task 2: Render messages through MarkdownMessage

**Files:**
- Modify: `web/src/pages/workspace/ui/MessageTimeline.tsx`
- Test: `web/src/pages/workspace/ui/MessageTimeline.test.tsx`

**Interfaces:**
- Consumes: `MarkdownMessage` from `@/shared/ui/MarkdownMessage` (Task 1) — `{ text: string }`.

- [ ] **Step 1: Write the failing test**

Create `web/src/pages/workspace/ui/MessageTimeline.test.tsx`:

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { WorkspaceMessage } from '@/entities/agent-event/model/types'

import { MessageTimeline } from './MessageTimeline'

function message(overrides: Partial<WorkspaceMessage> = {}): WorkspaceMessage {
  return { id: 'm1', author: 'agent', text: 'hello', ...overrides }
}

describe('MessageTimeline', () => {
  it('shows the empty state when there are no messages', () => {
    render(<MessageTimeline messages={[]} />)
    expect(screen.getByText('Ask an operational question to begin.')).not.toBeNull()
  })

  it('renders user and agent messages with markdown applied', () => {
    render(
      <MessageTimeline
        messages={[
          message({ id: 'u1', author: 'user', text: '**status**?' }),
          message({ id: 'a1', author: 'agent', text: 'All **healthy**' }),
        ]}
      />,
    )
    expect(screen.getByText('You')).not.toBeNull()
    expect(screen.getByText('Agent')).not.toBeNull()
    expect(screen.getByText('status').closest('strong')).not.toBeNull()
    expect(screen.getByText('healthy').closest('strong')).not.toBeNull()
  })

  it('keeps the waiting placeholder for an empty agent message', () => {
    render(<MessageTimeline messages={[message({ id: 'a1', author: 'agent', text: '' })]} />)
    expect(screen.getByText('Waiting for Agent…')).not.toBeNull()
  })
})
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `cd web && npx vitest run src/pages/workspace/ui/MessageTimeline.test.tsx`

Expected: FAIL — the markdown assertion fails because `MessageTimeline` still renders plain text (`**status**` appears literally, no `<strong>` element).

- [ ] **Step 3: Implement the timeline rendering**

Replace the message body in `web/src/pages/workspace/ui/MessageTimeline.tsx`:

```tsx
import { Empty, Flex, Typography } from 'antd'

import type { WorkspaceMessage } from '@/entities/agent-event/model/types'
import { MarkdownMessage } from '@/shared/ui/MarkdownMessage'

export function MessageTimeline({ messages }: { messages: WorkspaceMessage[] }) {
  if (messages.length === 0) {
    return <Empty description="Ask an operational question to begin." image={Empty.PRESENTED_IMAGE_SIMPLE} />
  }
  return (
    <Flex vertical gap={12} aria-live="polite">
      {messages.map((message) => (
        <article key={message.id} aria-label={`${message.author} message`}>
          <Typography.Text strong>{message.author === 'user' ? 'You' : 'Agent'}</Typography.Text>
          {message.text ? (
            <MarkdownMessage text={message.text} />
          ) : (
            <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
              Waiting for Agent…
            </Typography.Paragraph>
          )}
        </article>
      ))}
    </Flex>
  )
}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd web && npx vitest run src/pages/workspace/ui/MessageTimeline.test.tsx`

Expected: PASS (3 tests).

- [ ] **Step 5: Run the full frontend checks**

Run: `cd web && npx vitest run && npm run typecheck && npm run lint`

Expected: all tests pass, `tsc` clean, ESLint clean (0 warnings).

- [ ] **Step 6: Commit**

```bash
git add web/src/pages/workspace/ui/MessageTimeline.tsx web/src/pages/workspace/ui/MessageTimeline.test.tsx
git commit -m "feat: render chat messages with MarkdownMessage"
```

---

### Task 3: End-to-end verification

**Files:** none (verification only).

- [ ] **Step 1: Re-run all frontend checks**

Run: `cd web && npx vitest run && npm run typecheck && npm run lint`

Expected: `19 passed` test files (90+ tests), clean typecheck, clean lint.

- [ ] **Step 2: Verify in the browser**

With the API server (`uv run uvicorn tianji_ops_agent.api.app:create_app --factory --host 0.0.0.0 --port 8000`) and Vite (`npm run dev` in `web/`) running, open `http://localhost:5173/workspace`, paste a valid bearer token, and send a message.

Expected: the Agent reply renders with styled markdown — **bold**, lists, fenced code blocks with highlighted syntax, and tables — instead of raw markdown text. No console errors.

- [ ] **Step 3: Final commit if anything changed**

If Step 1 or Step 2 surfaced a needed tweak, commit it with a descriptive message. Otherwise nothing to commit.
