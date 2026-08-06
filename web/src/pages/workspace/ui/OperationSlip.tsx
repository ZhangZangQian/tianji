import { useState } from 'react'

import type { WorkspaceToolCall } from '@/entities/agent-event/model/types'

function highlightJson(value: unknown): string {
  const rendered = typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2)
  const bounded = rendered.length > 8_000 ? `${rendered.slice(0, 8_000)}…` : rendered
  const escaped = bounded.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  // highlight bare JSON keys:  "key": value
  return escaped.replace(/^(\s*)("(?:[^"\\]|\\.)*")(:)/gm, '$1<span class="tj-k">$2</span>$3')
}

export function OperationSlip({ toolCall }: { toolCall: WorkspaceToolCall }) {
  const [open, setOpen] = useState(false)
  const hasDetails = toolCall.arguments !== undefined || (toolCall.status === 'completed' && toolCall.result !== undefined)
  return (
    <article className={`tj-slip${open ? ' tj-slip--open' : ''}`} data-testid="operation-slip">
      <div
        className="tj-slip__hd"
        role="button"
        tabIndex={hasDetails ? 0 : -1}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          if (hasDetails && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault()
            setOpen((value) => !value)
          }
        }}
      >
        <span className="tj-slip__rail" aria-hidden="true" />
        <span className="tj-slip__tname">{toolCall.toolName}</span>
        <span className="tj-slip__state">
          {toolCall.status === 'completed' ? 'completed' : 'proposed'}
        </span>
        {toolCall.status === 'completed' && <span className="tj-slip__chev" aria-hidden="true">▶</span>}
      </div>
      <div className="tj-slip__bd">
        {toolCall.arguments !== undefined && (
          <div className="tj-well">
            <span className="tj-well__lab">arguments</span>
            <pre dangerouslySetInnerHTML={{ __html: highlightJson(toolCall.arguments) }} />
          </div>
        )}
        {toolCall.status === 'completed' && toolCall.result !== undefined && (
          <div className="tj-well">
            <span className="tj-well__lab">result</span>
            <pre dangerouslySetInnerHTML={{ __html: highlightJson(toolCall.result) }} />
          </div>
        )}
      </div>
    </article>
  )
}
