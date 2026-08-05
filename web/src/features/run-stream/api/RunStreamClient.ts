import { apiPath } from '@/shared/config/runtime-config'

import { SseParser } from './parse-sse'

const TERMINAL_EVENTS = new Set(['run_finished', 'run_failed', 'run_cancelled'])

export type RunStreamEvent = {
  id: number
  event: string
  data: unknown
}

export type RunStreamState = {
  status: 'connecting' | 'open' | 'reconnecting' | 'offline' | 'terminal' | 'auth-error' | 'error'
  detail?: string
}

export type RunStreamSubscription = {
  runId: string
  token: string
  lastEventId?: number
  signal?: AbortSignal
  onEvent(event: RunStreamEvent): void
  onState?(state: RunStreamState): void
}

type ClientDependencies = {
  fetchImpl?: typeof fetch
  sleep?: (milliseconds: number, signal: AbortSignal) => Promise<void>
  random?: () => number
}

export class RunStreamClient {
  private readonly fetchImpl: typeof fetch
  private readonly sleep: (milliseconds: number, signal: AbortSignal) => Promise<void>
  private readonly random: () => number
  private activeController: AbortController | null = null

  constructor(dependencies: ClientDependencies = {}) {
    this.fetchImpl = dependencies.fetchImpl ?? fetch.bind(globalThis)
    this.sleep = dependencies.sleep ?? abortableDelay
    this.random = dependencies.random ?? Math.random
  }

  subscribe(subscription: RunStreamSubscription): () => void {
    this.activeController?.abort()
    const controller = new AbortController()
    this.activeController = controller
    const abortFromCaller = () => controller.abort()
    subscription.signal?.addEventListener('abort', abortFromCaller, { once: true })
    if (subscription.signal?.aborted) controller.abort()
    void this.consume(subscription, controller.signal)

    return () => {
      subscription.signal?.removeEventListener('abort', abortFromCaller)
      controller.abort()
      if (this.activeController === controller) this.activeController = null
    }
  }

  private async consume(subscription: RunStreamSubscription, signal: AbortSignal): Promise<void> {
    let lastEventId = validateInitialEventId(subscription.lastEventId)
    let attempt = 0
    subscription.onState?.({ status: 'connecting' })
    while (!signal.aborted) {
      try {
        const headers = new Headers({
          Accept: 'text/event-stream',
          Authorization: `Bearer ${subscription.token}`,
        })
        if (lastEventId !== null) headers.set('Last-Event-ID', String(lastEventId))
        const response = await this.fetchImpl(
          apiPath(`/v1/runs/${encodeURIComponent(subscription.runId)}/events`),
          { headers, signal },
        )
        if (response.status === 401 || response.status === 403) {
          subscription.onState?.({ status: 'auth-error', detail: 'Stream access was denied' })
          return
        }
        if (!response.ok) {
          if (response.status < 500) {
            subscription.onState?.({ status: 'error', detail: 'Stream request failed' })
            return
          }
          throw new Error('Stream service unavailable')
        }
        if (!response.body) throw new Error('Stream response was empty')
        subscription.onState?.({ status: 'open' })
        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        const parser = new SseParser()
        let receivedData = false
        while (!signal.aborted) {
          const { done, value } = await reader.read()
          let parsed
          try {
            parsed = done
              ? parser.finish()
              : parser.push(decoder.decode(value, { stream: true }))
          } catch {
            subscription.onState?.({ status: 'error', detail: 'Stream returned malformed data' })
            return
          }
          for (const event of parsed) {
            receivedData = true
            attempt = 0
            if (lastEventId !== null && event.id <= lastEventId) continue
            let data: unknown
            try {
              data = JSON.parse(event.data)
            } catch {
              subscription.onState?.({ status: 'error', detail: 'Stream returned malformed data' })
              return
            }
            lastEventId = event.id
            subscription.onEvent({ id: event.id, event: event.event, data })
            if (isTerminal(event.event, data)) {
              subscription.onState?.({ status: 'terminal' })
              return
            }
          }
          if (done) break
        }
        if (signal.aborted) return
        if (receivedData) attempt = 0
      } catch (error) {
        if (signal.aborted || isAbortError(error)) return
      }
      const delay = retryDelay(attempt, this.random())
      attempt += 1
      subscription.onState?.({ status: isOffline() ? 'offline' : 'reconnecting' })
      try {
        await this.sleep(delay, signal)
      } catch (error) {
        if (signal.aborted || isAbortError(error)) return
        subscription.onState?.({ status: 'error', detail: 'Stream reconnect failed' })
        return
      }
    }
  }
}

function isOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

function validateInitialEventId(value: number | undefined): number | null {
  if (value === undefined) return null
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new Error('Last event ID must be a non-negative safe integer')
  }
  return value
}

function isTerminal(eventName: string, data: unknown): boolean {
  if (TERMINAL_EVENTS.has(eventName)) return true
  if (!data || typeof data !== 'object' || !('type' in data)) return false
  return typeof data.type === 'string' && TERMINAL_EVENTS.has(data.type)
}

function retryDelay(attempt: number, random: number): number {
  const base = Math.min(4_000, 250 * 2 ** Math.min(attempt, 4))
  return Math.round(base + base * 0.25 * Math.max(0, Math.min(1, random)))
}

function abortableDelay(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(resolve, milliseconds)
    signal.addEventListener(
      'abort',
      () => {
        window.clearTimeout(timeout)
        reject(new DOMException('Aborted', 'AbortError'))
      },
      { once: true },
    )
  })
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
