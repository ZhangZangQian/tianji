---
version: 1
name: Tianji Agentic
description: A conversation-first visual system for a focused intelligent operations agent.
colors:
  accent: '#FF5701'
  canvas: '#F6F6F1'
  surface: '#FFFFFF'
  foreground: '#111827'
  foreground-secondary: '#374151'
  muted: '#6B7280'
  border: '#D7D8D1'
  border-soft: '#E9E9E3'
typography:
  display: 'Playfair Display, Noto Serif SC, serif'
  body: 'Noto Sans SC, system-ui, sans-serif'
  data: 'JetBrains Mono, ui-monospace, monospace'
shape:
  control-radius: 6px
  surface-radius: 8px
---

# Tianji Agentic Design System

Tianji is an operations agent, not a telemetry dashboard. The interface leads with the operator's question and keeps evidence close to the answer. Hierarchy comes from typography, whitespace, and thin borders.

## Principles

- Conversation first: the question, answer, and evidence are the primary workspace.
- Quiet operations: use neutral surfaces for most UI and reserve orange for focus, selection, and primary action.
- Honest controls: do not render editable-looking controls unless their state affects the product.
- Flat structure: avoid decorative cards, nested cards, and ambient shadows.
- Stable density: controls use predictable dimensions and do not shift when content changes.

## Typography

Use the display stack only for product identity and page-level headings. Use Noto Sans SC for navigation, controls, body copy, and dense operational content. Use JetBrains Mono for identifiers, timestamps, metrics, and evidence metadata. Letter spacing is always zero.

## Components

- Navigation: white rail, 236 px desktop width, orange-tinted active row, six destinations in a 3 x 2 mobile grid.
- Top bar: 64 px desktop and 52 px mobile, with a single bottom border.
- Workspace: centered single column, maximum 900 px, no outer card.
- Controls: 6 px radius, 40-44 px primary targets, visible orange focus ring.
- Surfaces: white with 1 px neutral border and at most 8 px radius.
- Composer: sticky to the workspace bottom, white surface, orange send action.
- Evidence: inline bordered strip using data typography, never a separate inspector card.

## States

Use green, amber, red, and blue only for semantic feedback that needs user attention. Do not expose run phases, budget, elapsed time, or activity telemetry in the primary workspace. Preserve those domain values behind the presentation boundary.
