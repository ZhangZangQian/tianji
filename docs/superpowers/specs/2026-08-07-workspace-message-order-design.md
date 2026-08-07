# Workspace Message Order Design

## Goal

Render multi-turn conversations in turn order: `A1 -> B1 -> A2 -> B2`, where `A` is the user and `B` is Tianji.

## Root Cause

User messages and pending agent placeholders are inserted into Workspace state in the correct conversational order. When the first agent delta arrives, its placeholder receives a server event position. `MessageTimeline` then sorts all timeline entries by that position while treating `null` positions as `-1`. Every user message therefore moves ahead of every positioned agent reply, producing `A1 -> A2 -> B1 -> B2`.

## Design

`MessageTimeline` will filter message entries while preserving the reducer's insertion order. It will not apply the server event-position sort.

The reducer already appends each submitted turn as a user message followed by an agent placeholder. Streaming deltas update the latest agent placeholder in place, so insertion order remains the canonical conversation order without additional sequence state.

Server event positions remain available for event replay, deduplication, and operational-event ordering. This change only affects the simplified conversation renderer, which intentionally excludes tool calls and approvals.

## Scope

- Change `MessageTimeline` to preserve message insertion order.
- Add a regression test covering two completed turns with mixed `null` and numeric positions.
- Do not change event streaming, reducer state shape, API payloads, or operational timeline sorting.

## Verification

The component test must render input ordered as user 1, agent 1, user 2, agent 2 and assert that the visible message rows retain exactly that order. Existing Workspace, reducer, streaming, typecheck, lint, and build verification must remain green.
