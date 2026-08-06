import { Flex, Grid } from 'antd'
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
import type { ConversationScope } from '@/entities/conversation/api/conversations'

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
    <section aria-labelledby="workspace-title">
      <Flex vertical gap={14}>
        <div style={{ padding: '18px 20px 0' }}>
          <h1 id="workspace-title" className="tj-page-title" style={{ margin: 0, fontSize: 17, fontWeight: 600, color: 'var(--tianji-ink)' }}>
            {t('workspace.agentWorkspace')}
          </h1>
          <p style={{ margin: '1px 0 0', fontSize: 12, color: 'var(--tianji-ink-2)' }}>{t('workspace.subtitle')}</p>
        </div>
        <ConnectionBanner status={state.status} error={state.error} connection={state.connection} />
        <Flex align="flex-start" wrap={compactRail} gap={0}>
          <div style={{ flex: '1 1 520px', minWidth: 0, padding: '0 20px' }}>
            <Flex vertical gap={14}>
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
            </Flex>
          </div>
          <RunContextRail state={state} compact={compactRail} />
        </Flex>
        <Flex align="center" gap={8} wrap style={{ padding: '0 20px 6px' }}>
          <input
            id="workspace-token"
            type="password"
            autoComplete="off"
            aria-label={t('workspace.bearerToken')}
            placeholder={t('workspace.tokenPlaceholder')}
            value={token}
            onChange={(event) => setToken(event.target.value)}
            style={{
              flex: '1 1 260px',
              maxWidth: 420,
              fontFamily: 'var(--tianji-mono)',
              fontSize: 11.5,
              padding: '5px 10px',
              color: 'var(--tianji-ink)',
              background: 'var(--tianji-panel)',
              border: '1px solid var(--tianji-hair-2)',
              borderRadius: 'var(--tianji-r)',
              outline: 'none',
            }}
          />
        </Flex>
      </Flex>
    </section>
  )
}

function safeErrorDetail(error: unknown, t: TFunction): string {
  if (error instanceof ApiError) return error.detail
  return t('common.requestFailed')
}

function isAgentEvent(value: unknown): value is { type: string; [key: string]: unknown } {
  return value !== null && typeof value === 'object' && 'type' in value && typeof value.type === 'string'
}
