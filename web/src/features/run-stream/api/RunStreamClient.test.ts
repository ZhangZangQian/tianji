import { describe, expect, it, vi } from 'vitest'

import { RunStreamClient, type RunStreamEvent } from './RunStreamClient'

function streamResponse(chunks: string[], status = 200): Response {
  const encoder = new TextEncoder()
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const chunk of chunks) {
          controller.enqueue(encoder.encode(chunk))
        }
        controller.close()
      },
    }),
    { status, headers: { 'Content-Type': 'text/event-stream' } },
  )
}

function waitForEvent(
  client: RunStreamClient,
  options: Omit<Parameters<RunStreamClient['subscribe']>[0], 'onEvent'>,
): Promise<RunStreamEvent> {
  return new Promise((resolve) => {
    client.subscribe({ ...options, onEvent: resolve })
  })
}

describe('RunStreamClient', () => {
  it('parses events split across ReadableStream chunks', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      streamResponse([
        'id: 4\nevent: run_fin',
        'ished\ndata: {"type":"run_finished",',
        '"outcome":"responded"}\n\n',
      ]),
    )
    const client = new RunStreamClient({ fetchImpl: fetchMock })

    const event = await waitForEvent(client, {
      runId: 'run-1',
      token: 'secret-token',
    })

    expect(event).toEqual({
      id: 4,
      event: 'run_finished',
      data: { type: 'run_finished', outcome: 'responded' },
    })
  })

  it('reconnects with Last-Event-ID and deduplicates replayed positions', async () => {
    const first = 'id: 1\nevent: message_delta\ndata: {"type":"message_delta","text":"A"}\n\n'
    const second = [
      first,
      'id: 2\nevent: run_finished\ndata: {"type":"run_finished","outcome":"responded"}\n\n',
    ].join('')
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(streamResponse([first]))
      .mockResolvedValueOnce(streamResponse([second]))
    const events: RunStreamEvent[] = []
    let resolveTerminal: (() => void) | undefined
    const terminal = new Promise<void>((resolve) => {
      resolveTerminal = resolve
    })
    const client = new RunStreamClient({
      fetchImpl: fetchMock,
      sleep: async () => undefined,
      random: () => 0,
    })

    client.subscribe({
      runId: 'run-1',
      token: 'secret-token',
      onEvent(event) {
        events.push(event)
        if (event.event === 'run_finished') resolveTerminal?.()
      },
    })
    await terminal

    expect(events.map((event) => event.id)).toEqual([1, 2])
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const secondHeaders = new Headers((fetchMock.mock.calls[1]?.[1] as RequestInit).headers)
    expect(secondHeaders.get('Last-Event-ID')).toBe('1')
  })

  it('stops reconnecting after run_finished', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      streamResponse([
        'id: 1\nevent: run_finished\ndata: {"type":"run_finished","outcome":"responded"}\n\n',
      ]),
    )
    const client = new RunStreamClient({
      fetchImpl: fetchMock,
      sleep: async () => undefined,
    })

    await waitForEvent(client, { runId: 'run-1', token: 'secret-token' })
    await Promise.resolve()

    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it.each([401, 403])('does not retry %s', async (status) => {
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([], status))
    const states: string[] = []
    let resolveAuthFailure: (() => void) | undefined
    const authFailure = new Promise<void>((resolve) => {
      resolveAuthFailure = resolve
    })
    const client = new RunStreamClient({
      fetchImpl: fetchMock,
      sleep: async () => undefined,
    })

    client.subscribe({
      runId: 'run-1',
      token: 'secret-token',
      onEvent: vi.fn(),
      onState(state) {
        states.push(state.status)
        if (state.status === 'auth-error') resolveAuthFailure?.()
      },
    })
    await authFailure
    await Promise.resolve()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(states).toContain('auth-error')
  })

  it('treats malformed event IDs as terminal protocol errors', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      streamResponse(['id: not-a-number\nevent: message_delta\ndata: {"type":"message_delta"}\n\n']),
    )
    const states: string[] = []
    let resolveProtocolError: (() => void) | undefined
    const protocolError = new Promise<void>((resolve) => {
      resolveProtocolError = resolve
    })
    const client = new RunStreamClient({
      fetchImpl: fetchMock,
      sleep: async () => undefined,
    })

    client.subscribe({
      runId: 'run-1',
      token: 'secret-token',
      onEvent: vi.fn(),
      onState(state) {
        states.push(state.status)
        if (state.status === 'error') resolveProtocolError?.()
      },
    })
    await protocolError
    await Promise.resolve()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(states.at(-1)).toBe('error')
  })

  it('binds the default fetch to the global so streams survive detached invocation', async () => {
    const receivers: unknown[] = []
    const sensitiveFetch = function (
      this: unknown,
      _input: RequestInfo | URL,
      _init?: RequestInit,
    ): Promise<Response> {
      receivers.push(this)
      return Promise.resolve(
        streamResponse(['id: 1\nevent: run_finished\ndata: {"type":"run_finished","outcome":"responded"}\n\n']),
      )
    }
    vi.stubGlobal('fetch', sensitiveFetch)
    try {
      const client = new RunStreamClient({ sleep: async () => undefined, random: () => 0 })
      const event = await waitForEvent(client, {
        runId: 'run-1',
        token: 'secret-token',
      })
      expect(event.event).toBe('run_finished')
      expect(receivers[0]).toBe(globalThis)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('aborts the old stream when the selected run changes', async () => {
    const signals: AbortSignal[] = []
    const fetchMock = vi.fn().mockImplementation((_path: string, init: RequestInit) => {
      const signal = init.signal as AbortSignal
      signals.push(signal)
      if (signals.length === 1) {
        return new Promise<Response>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
        })
      }
      return Promise.resolve(
        streamResponse([
          'id: 1\nevent: run_finished\ndata: {"type":"run_finished","outcome":"responded"}\n\n',
        ]),
      )
    })
    const client = new RunStreamClient({ fetchImpl: fetchMock })

    client.subscribe({ runId: 'run-1', token: 'secret-token', onEvent: vi.fn() })
    await vi.waitFor(() => expect(signals).toHaveLength(1))
    const terminal = waitForEvent(client, { runId: 'run-2', token: 'secret-token' })

    expect(signals[0]?.aborted).toBe(true)
    await terminal
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})
