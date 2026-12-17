import { describe, expect, it, vi } from 'vitest'
import { streamChat } from './sse.js'

function streamResponse(chunks, { ok = true, status = 200, body = true, text = '' } = {}) {
  const encoder = new TextEncoder()
  return {
    ok,
    status,
    body: body
      ? new ReadableStream({
          start(controller) {
            for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
            controller.close()
          },
        })
      : null,
    text: async () => text,
  }
}

describe('streamChat SSE parser', () => {
  it('parses chunked events, ignores heartbeat comments and flushes trailing blocks', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      streamResponse([
        ': heartbeat\n\n',
        'event: meta\r\ndata: {"run_id":"r1","mode":"fallback"}\r\n\r\n',
        'event: delta\ndata: {"text":"你',
        '好"}\n\n',
        'event: uncertainty\ndata: {"level":"medium","reason":"歧义"}\n\n',
        'event: done\ndata: {"run_id":"r1","mode":"fallback"}',
      ]),
    )
    vi.stubGlobal('fetch', fetchMock)
    const onEvent = vi.fn()

    await streamChat('NEU 是什么档位？', { onEvent })

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/chat',
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({ question: 'NEU 是什么档位？' }),
      }),
    )
    expect(onEvent.mock.calls).toEqual([
      ['meta', { run_id: 'r1', mode: 'fallback' }],
      ['delta', { text: '你好' }],
      ['uncertainty', { level: 'medium', reason: '歧义' }],
      ['done', { run_id: 'r1', mode: 'fallback' }],
    ])
  })

  it('falls back to a raw payload for non-JSON data and forwards the abort signal', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      streamResponse(['event: note\ndata: not-json\n\n']),
    )
    vi.stubGlobal('fetch', fetchMock)
    const controller = new AbortController()
    const onEvent = vi.fn()

    await streamChat('q', { onEvent, signal: controller.signal })

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/chat',
      expect.objectContaining({ signal: controller.signal }),
    )
    expect(onEvent).toHaveBeenCalledWith('note', { raw: 'not-json' })
  })

  it('throws the response detail for non-2xx or missing body responses', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(streamResponse([], { ok: false, status: 500, body: false, text: 'boom' })),
    )
    await expect(streamChat('q', { onEvent: vi.fn() })).rejects.toThrow('boom')

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(streamResponse([], { ok: false, status: 503, body: false })),
    )
    await expect(streamChat('q', { onEvent: vi.fn() })).rejects.toThrow('HTTP 503')
  })
})
