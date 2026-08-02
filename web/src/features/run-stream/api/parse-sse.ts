const MAX_BUFFER_BYTES = 256 * 1024

export type ParsedSseEvent = {
  id: number
  event: string
  data: string
}

export class SseParser {
  private buffer = ''

  push(chunk: string): ParsedSseEvent[] {
    this.buffer += chunk
    if (this.buffer.length > MAX_BUFFER_BYTES) {
      throw new Error('Stream event exceeded the supported size')
    }
    const normalized = this.buffer.replaceAll('\r\n', '\n').replaceAll('\r', '\n')
    const blocks = normalized.split('\n\n')
    this.buffer = blocks.pop() ?? ''
    return blocks.flatMap((block) => {
      const parsed = parseBlock(block)
      return parsed ? [parsed] : []
    })
  }

  finish(): ParsedSseEvent[] {
    if (!this.buffer.trim()) return []
    const parsed = parseBlock(this.buffer.replaceAll('\r\n', '\n').replaceAll('\r', '\n'))
    this.buffer = ''
    return parsed ? [parsed] : []
  }
}

function parseBlock(block: string): ParsedSseEvent | null {
  let rawId: string | null = null
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue
    const separator = line.indexOf(':')
    const field = separator === -1 ? line : line.slice(0, separator)
    let value = separator === -1 ? '' : line.slice(separator + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'id') rawId = value
    else if (field === 'event') event = value || 'message'
    else if (field === 'data') data.push(value)
  }
  if (rawId === null || data.length === 0) return null
  if (!/^\d+$/.test(rawId)) throw new Error('Stream returned an invalid event ID')
  const id = Number(rawId)
  if (!Number.isSafeInteger(id) || id < 0) {
    throw new Error('Stream returned an invalid event ID')
  }
  return { id, event, data: data.join('\n') }
}
