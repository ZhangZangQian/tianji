import { Grid } from 'antd'
import { useEffect, useMemo, useReducer, useRef, useState } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'

import { createInitialWorkspaceState, workspaceReducer } from '@/entities/agent-event/model/workspace-reducer'
import { useApprovalDecision } from '@/features/approval-decision/api/useApprovalDecision'
import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useCancelRun } from '@/features/cancel-run/api/useCancelRun'
import { useCreateConversation } from '@/features/create-conversation/api/useCreateConversation'
import { RunStreamClient } from '@/features/run-stream/api/RunStreamClient'
import { useSendMessage } from '@/features/send-message/api/useSendMessage'
import { ApiError } from '@/shared/api/ApiError'
import { layoutTokens } from '@/app/theme/tokens'
import type { ConversationScope } from '@/entities/conversation/api/conversations'
import { PageHeader } from '@/shared/ui/PageHeader'

import styles from './WorkspacePage.module.css'
import { ConnectionBanner } from './ui/ConnectionBanner'
import { MessageComposer } from './ui/MessageComposer'
import { MessageTimeline } from './ui/MessageTimeline'
import { RunContextRail } from './ui/RunContextRail'
import { RunDeck } from './ui/RunDeck'

const DEFAULT_SCOPE: ConversationScope = { environment: null, cluster_ids: [], namespaces: [] }

export function WorkspacePage() {
  const { t } = useTranslation()
  const token = useAuthStore((state) => state.token) ?? ''
  const setToken = useAuthStore((state) => state.setToken)
  const [state, dispatch] = useReducer(workspaceReducer, undefined, createInitialWorkspaceState)
  const [draft, setDraft] = useState('')
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [runId, setRunId] = useState<string | null>(null)
  const [cancellationRequested, setCancellationRequested] = useState(false)
  const [scope, setScope] = useState<ConversationScope>(DEFAULT_SCOPE)
  const createConversation = useCreateConversation()
  const sendMessage = useSendMessage()
  const cancelRun = useCancelRun()
  const approvalDecision = useApprovalDecision()
  const streamClient = useMemo(() => new RunStreamClient(), [])
  const screens = Grid.useBreakpoint()
  const compactRail = screens.md === false
  const stackedLayout = useMediaQuery(`(max-width: ${layoutTokens.wideLayoutMinWidth - 1}px)`)
  const composerRef = useRef<HTMLTextAreaElement>(null)
  const applySuggestion = (text: string) => {
    setDraft(text)
    composerRef.current?.focus()
  }

  useEffect(() => {
    if (!runId || !token) return
    return streamClient.subscribe({
      runId,
      token,
      onEvent: (streamEvent) => {
        if (isAgentEvent(streamEvent.data)) {
          dispatch({ type: 'agent_event', position: streamEvent.id, event: streamEvent.data })
        }
      },
      onState: (streamState) => dispatch({ type: 'connection_changed', status: streamState.status }),
    })
  }, [runId, streamClient, token])

  const submit = async () => {
    const text = draft.trim()
    if (!token || !text || sendMessage.isPending || cancelRun.isPending) return
    try {
      let currentConversation = conversationId
      if (!currentConversation) {
        dispatch({ type: 'conversation_creating' })
        const created = await createConversation.mutateAsync()
        currentConversation = created.id
        setConversationId(created.id)
        setScope(created.scope ?? DEFAULT_SCOPE)
      }
      const run = await sendMessage.mutateAsync({ conversationId: currentConversation, text })
      dispatch({ type: 'message_submitted', text })
      setDraft('')
      setRunId(run.id)
    } catch (error) {
      dispatch({ type: 'request_failed', detail: safeErrorDetail(error, t) })
    }
  }

  const cancel = async () => {
    if (!runId || cancellationRequested) return
    const selectedRunId = runId
    const previousStatus = state.status
    setCancellationRequested(true)
    setRunId(null)
    dispatch({ type: 'cancellation_requested' })
    try {
      await cancelRun.mutateAsync(selectedRunId)
      dispatch({ type: 'cancelled' })
    } catch (error) {
      setRunId(selectedRunId)
      dispatch({
        type: 'cancellation_failed',
        status: previousStatus,
        detail: safeErrorDetail(error, t),
      })
    } finally {
      setCancellationRequested(false)
    }
  }

  const decideApproval = async (approvalId: string, approved: boolean) => {
    await approvalDecision.mutateAsync({ approvalId, approved })
    dispatch({ type: 'approval_decided', id: approvalId, approved })
  }

  const reset = () => {
    setConversationId(null)
    setRunId(null)
    setCancellationRequested(false)
    setDraft('')
    setScope(DEFAULT_SCOPE)
    dispatch({ type: 'reset' })
  }

  return (
    <section aria-label={t('workspace.agentWorkspace')} className={styles.workspace}>
      <PageHeader title={t('workspace.agentWorkspace')} subtitle={t('workspace.subtitle')} />
      <ConnectionBanner status={state.status} error={state.error} connection={state.connection} />
      <div
        className={`${styles.workspace__layout} ${stackedLayout ? styles['workspace__layout--stacked'] : ''}`}
      >
        <div className={styles.workspace__main}>
          <RunDeck status={state.status} scope={scope} onNewSession={reset} />
          <MessageTimeline
            items={state.timeline}
            approvalsDisabled={cancellationRequested || cancelRun.isPending}
            onApprovalDecision={decideApproval}
            onSuggestion={applySuggestion}
          />
          <MessageComposer
            draft={draft}
            disabled={!token || sendMessage.isPending || cancellationRequested || cancelRun.isPending}
            sending={sendMessage.isPending || createConversation.isPending}
            canCancel={Boolean(runId) && !['completed', 'failed', 'cancelled'].includes(state.status)}
            cancelling={cancellationRequested || cancelRun.isPending}
            textareaRef={composerRef}
            onDraftChange={setDraft}
            onSend={() => void submit()}
            onCancel={() => void cancel()}
          />
        </div>
        <RunContextRail state={state} compact={compactRail} />
      </div>
      <div className={styles.workspace__tokenRow}>
          <input
            id="workspace-token"
            type="password"
            autoComplete="off"
            aria-label={t('workspace.bearerToken')}
            placeholder={t('workspace.tokenPlaceholder')}
            value={token}
            onChange={(event) => setToken(event.target.value)}
            className={styles.workspace__tokenInput}
          />
      </div>
    </section>
  )
}

function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches)

  useEffect(() => {
    const mediaQuery = window.matchMedia(query)
    const update = (event: MediaQueryListEvent) => setMatches(event.matches)
    mediaQuery.addEventListener('change', update)
    return () => mediaQuery.removeEventListener('change', update)
  }, [query])

  return matches
}

function safeErrorDetail(error: unknown, t: TFunction): string {
  if (error instanceof ApiError) return error.detail
  return t('common.requestFailed')
}

function isAgentEvent(value: unknown): value is { type: string; [key: string]: unknown } {
  return value !== null && typeof value === 'object' && 'type' in value && typeof value.type === 'string'
}
