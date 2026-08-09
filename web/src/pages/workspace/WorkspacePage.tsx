import { PlusOutlined } from '@ant-design/icons'
import { Button } from 'antd'
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'

import { createInitialWorkspaceState, workspaceReducer } from '@/entities/agent-event/model/workspace-reducer'
import type { ConversationScope } from '@/entities/conversation/api/conversations'
import type { WorkspaceTargetCatalog } from '@/entities/conversation/api/workspace-targets'
import { useAuthStore } from '@/features/auth-session/model/auth-store'
import { useCancelRun } from '@/features/cancel-run/api/useCancelRun'
import { useCreateConversation } from '@/features/create-conversation/api/useCreateConversation'
import { RunStreamClient } from '@/features/run-stream/api/RunStreamClient'
import { useWorkspaceTargets } from '@/features/select-conversation-scope/api/useWorkspaceTargets'
import { WorkspaceScopeSelector } from '@/features/select-conversation-scope/ui/WorkspaceScopeSelector'
import { useSendMessage } from '@/features/send-message/api/useSendMessage'
import { ApiError } from '@/shared/api/ApiError'

import { ConnectionBanner } from './ui/ConnectionBanner'
import { MessageComposer } from './ui/MessageComposer'
import { MessageTimeline } from './ui/MessageTimeline'
import { useConversationAutoScroll } from './ui/useConversationAutoScroll'

const DEFAULT_SCOPE: ConversationScope = { environment: null, cluster_ids: [], namespaces: [] }

export function WorkspacePage() {
  const { t } = useTranslation()
  const token = useAuthStore((state) => state.token) ?? ''
  const [state, dispatch] = useReducer(workspaceReducer, undefined, createInitialWorkspaceState)
  const { conversationRef, onConversationScroll } = useConversationAutoScroll(state.timeline)
  const [draft, setDraft] = useState('')
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [runId, setRunId] = useState<string | null>(null)
  const [submissionPending, setSubmissionPending] = useState(false)
  const [cancellationRequested, setCancellationRequested] = useState(false)
  const [scope, setScope] = useState<ConversationScope>(DEFAULT_SCOPE)
  const createConversation = useCreateConversation()
  const sendMessage = useSendMessage()
  const cancelRun = useCancelRun()
  const workspaceTargets = useWorkspaceTargets()
  const streamClient = useMemo(() => new RunStreamClient(), [])
  const composerRef = useRef<HTMLTextAreaElement>(null)
  const requestGenerationRef = useRef(0)
  const activeSubmissionRef = useRef<symbol | null>(null)
  const activeCancellationRef = useRef<symbol | null>(null)
  const previousTokenRef = useRef(token)
  const catalogReady = Boolean(token && workspaceTargets.data && !workspaceTargets.isFetching)
  const hasValidScope = catalogReady && isScopeValid(scope, workspaceTargets.data)
  const hasScopeDraft = Boolean(scope.environment || scope.cluster_ids.length || scope.namespaces.length)

  const reset = useCallback(() => {
    requestGenerationRef.current += 1
    activeSubmissionRef.current = null
    activeCancellationRef.current = null
    setConversationId(null)
    setRunId(null)
    setSubmissionPending(false)
    setCancellationRequested(false)
    setDraft('')
    setScope(DEFAULT_SCOPE)
    dispatch({ type: 'reset' })
  }, [])

  useEffect(() => {
    if (previousTokenRef.current === token) return
    previousTokenRef.current = token
    reset()
  }, [reset, token])

  useEffect(() => {
    if (!workspaceTargets.data || conversationId) return
    setScope((current) => reconcileScope(current, workspaceTargets.data))
  }, [conversationId, workspaceTargets.data])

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

  const applySuggestion = (text: string) => {
    setDraft(text)
    composerRef.current?.focus()
  }

  const submit = async () => {
    const text = draft.trim()
    if (
      !token ||
      !text ||
      !hasValidScope ||
      activeSubmissionRef.current ||
      activeCancellationRef.current
    ) return
    const requestGeneration = requestGenerationRef.current
    const submission = Symbol('workspace-submission')
    activeSubmissionRef.current = submission
    setSubmissionPending(true)
    try {
      let currentConversation = conversationId
      if (!currentConversation) {
        dispatch({ type: 'conversation_creating' })
        const created = await createConversation.mutateAsync(scope)
        if (requestGeneration !== requestGenerationRef.current) return
        currentConversation = created.id
        setConversationId(created.id)
        setScope(created.scope ?? scope)
      }
      const run = await sendMessage.mutateAsync({ conversationId: currentConversation, text })
      if (requestGeneration !== requestGenerationRef.current) return
      dispatch({ type: 'message_submitted', text })
      setDraft('')
      setRunId(run.id)
    } catch (error) {
      if (requestGeneration !== requestGenerationRef.current) return
      dispatch({ type: 'request_failed', detail: safeErrorDetail(error, t) })
    } finally {
      if (activeSubmissionRef.current === submission) {
        activeSubmissionRef.current = null
        setSubmissionPending(false)
      }
    }
  }

  const cancel = async () => {
    if (!runId || activeCancellationRef.current) return
    const selectedRunId = runId
    const previousStatus = state.status
    const requestGeneration = requestGenerationRef.current
    const cancellation = Symbol('workspace-cancellation')
    activeCancellationRef.current = cancellation
    setCancellationRequested(true)
    setRunId(null)
    dispatch({ type: 'cancellation_requested' })
    try {
      await cancelRun.mutateAsync(selectedRunId)
      if (requestGeneration !== requestGenerationRef.current) return
      dispatch({ type: 'cancelled' })
    } catch (error) {
      if (requestGeneration !== requestGenerationRef.current) return
      setRunId(selectedRunId)
      dispatch({
        type: 'cancellation_failed',
        status: previousStatus,
        detail: safeErrorDetail(error, t),
      })
    } finally {
      if (activeCancellationRef.current === cancellation) {
        activeCancellationRef.current = null
        setCancellationRequested(false)
      }
    }
  }

  return (
    <section className="tj-workspace" aria-labelledby="workspace-title">
      <div className="tj-workspace__inner">
        <header className="tj-workspace__heading">
          <div>
            <h1 id="workspace-title">{t('workspace.promptTitle')}</h1>
          </div>
          <Button
            icon={<PlusOutlined />}
            aria-label={t('workspace.newSession')}
            disabled={!conversationId && state.timeline.length === 0 && !draft && !hasScopeDraft}
            onClick={reset}
          >
            {t('workspace.newSession')}
          </Button>
        </header>

        <WorkspaceScopeSelector
          scope={scope}
          locked={conversationId !== null}
          disabled={
            submissionPending ||
            cancellationRequested
          }
          onChange={setScope}
        />
        <div className="tj-workspace__banner">
          <ConnectionBanner status={state.status} error={state.error} connection={state.connection} />
        </div>
        <div
          className="tj-workspace__conversation"
          ref={conversationRef}
          onScroll={onConversationScroll}
        >
          <MessageTimeline items={state.timeline} status={state.status} onSuggestion={applySuggestion} />
        </div>
        <div className="tj-workspace__composer">
          <MessageComposer
            draft={draft}
            disabled={
              !token ||
              !hasValidScope ||
              !catalogReady ||
              submissionPending ||
              cancellationRequested
            }
            sending={submissionPending}
            canCancel={Boolean(runId) && !['completed', 'failed', 'cancelled'].includes(state.status)}
            cancelling={cancellationRequested}
            textareaRef={composerRef}
            onDraftChange={setDraft}
            onSend={() => void submit()}
            onCancel={() => void cancel()}
          />
        </div>
      </div>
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

function isScopeValid(scope: ConversationScope, catalog?: WorkspaceTargetCatalog): boolean {
  if (!catalog || !scope.environment?.trim() || scope.cluster_ids.length === 0) return false
  const environmentAllowed =
    catalog.allow_custom_environment ||
    catalog.environments.some(({ name }) => name === scope.environment)
  if (!environmentAllowed) return false
  const allowedClusters = new Set(
    catalog.clusters
      .filter(
        (cluster) =>
          cluster.environment === null || cluster.environment === scope.environment,
      )
      .map((cluster) => cluster.external_id),
  )
  if (scope.cluster_ids.some((clusterId) => !allowedClusters.has(clusterId))) return false
  return (
    catalog.allow_custom_namespaces ||
    scope.namespaces.every((namespace) => catalog.namespaces.includes(namespace))
  )
}

function reconcileScope(
  scope: ConversationScope,
  catalog: WorkspaceTargetCatalog,
): ConversationScope {
  const environment =
    scope.environment &&
    (catalog.allow_custom_environment ||
      catalog.environments.some(({ name }) => name === scope.environment))
      ? scope.environment
      : null
  const allowedClusters = new Set(
    catalog.clusters
      .filter(
        (cluster) =>
          environment !== null &&
          (cluster.environment === null || cluster.environment === environment),
      )
      .map((cluster) => cluster.external_id),
  )
  const clusterIds = scope.cluster_ids.filter((clusterId) => allowedClusters.has(clusterId))
  const namespaces = catalog.allow_custom_namespaces
    ? scope.namespaces
    : scope.namespaces.filter((namespace) => catalog.namespaces.includes(namespace))
  if (
    environment === scope.environment &&
    clusterIds.length === scope.cluster_ids.length &&
    namespaces.length === scope.namespaces.length
  ) {
    return scope
  }
  return { environment, cluster_ids: clusterIds, namespaces }
}
