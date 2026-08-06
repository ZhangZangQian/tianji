import type { TFunction } from 'i18next'

import type { WorkspaceStatus } from '@/entities/agent-event/model/types'
import type { StatusKind } from '@/shared/ui/StatusBadge'

/**
 * A run's lifecycle as a phase strip, newest phase last. `extra` lets a phase
 * carry a small monospace caption (e.g. the Skill that produced it).
 */
export const RUN_PHASES: Array<{ key: string; labelKey: string; extra?: string }> = [
  { key: 'queued', labelKey: 'runPhase.queued' },
  { key: 'diagnose', labelKey: 'runPhase.diagnose', extra: 'workload-health' },
  { key: 'measure', labelKey: 'runPhase.measure', extra: 'resource-usage' },
  { key: 'propose', labelKey: 'runPhase.propose' },
  { key: 'approval', labelKey: 'runPhase.approval', extra: 'human gate' },
  { key: 'execute', labelKey: 'runPhase.execute' },
  { key: 'verify', labelKey: 'runPhase.verify' },
]

/**
 * Map a workspace status to the segment states of the run phase strip.
 * `waiting-approval` parks the strip on the amber "approval" gate; terminal
 * states mark every phase complete and light the tape.
 */
export function phaseStateFor(
  status: WorkspaceStatus,
): { states: Record<string, 'done' | 'now' | 'todo'>; done: boolean } {
  const states: Record<string, 'done' | 'now' | 'todo'> = {}
  for (const phase of RUN_PHASES) states[phase.key] = 'todo'

  if (status === 'idle') {
    states.queued = 'done'
    return { states, done: false }
  }

  const progress = RUN_PHASES.findIndex((phase) => phase.key === 'approval')
  if (status === 'waiting-approval') {
    RUN_PHASES.slice(0, progress).forEach((phase) => {
      states[phase.key] = 'done'
    })
    states.approval = 'now'
    return { states, done: false }
  }

  if (status === 'streaming' || status === 'cancellation-requested') {
    RUN_PHASES.slice(0, progress).forEach((phase) => {
      states[phase.key] = 'done'
    })
    states.approval = 'done'
    states.execute = 'now'
    return { states, done: false }
  }

  // completed / failed / cancelled — everything done, tape lit
  RUN_PHASES.forEach((phase) => {
    states[phase.key] = 'done'
  })
  return { states, done: true }
}

/** StatusBadge variants are driven by these presentation-tone buckets. */
export function toneForStatus(status: WorkspaceStatus): StatusKind {
  if (status === 'waiting-approval') return 'warning'
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'error'
  if (status === 'streaming' || status === 'cancellation-requested') return 'running'
  return 'neutral'
}

export function formatStatus(status: WorkspaceStatus, t: TFunction): string {
  if (status === 'idle') return t('workspace.noActiveRun')
  const keys: Record<Exclude<WorkspaceStatus, 'idle'>, string> = {
    'creating-conversation': 'workspace.creatingConversation',
    queued: 'runPhase.queued',
    streaming: 'workspace.streaming',
    'cancellation-requested': 'workspace.cancellationRequested',
    reconnecting: 'workspace.reconnecting',
    'waiting-approval': 'approvals.required',
    'operation-terminal': 'workspace.operationOutcome',
    completed: 'workspace.completed',
    failed: 'workspace.runFailed',
    cancelled: 'workspace.cancelled',
  }
  const label = t(keys[status])
  return label.charAt(0).toLocaleUpperCase() + label.slice(1)
}
