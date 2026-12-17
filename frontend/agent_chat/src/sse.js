/**
 * Minimal SSE-over-fetch parser.
 *
 * EventSource cannot POST, so the chat stream is read from a fetch
 * ReadableStream. Each block is `event: <name>\ndata: <json>\n\n`; comment
 * lines (`: heartbeat`) are ignored. `onEvent` receives (type, payload).
 */
export async function streamChat(question, { onEvent, signal }) {
  const response = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ question }),
    signal,
  })

  if (!response.ok || !response.body) {
    let detail = `HTTP ${response.status}`
    try {
      const text = await response.text()
      if (text) detail = text
    } catch {
      /* keep the status text */
    }
    throw new Error(detail)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  const dispatch = (block) => {
    let type = null
    const dataLines = []
    for (const rawLine of block.split('\n')) {
      const line = rawLine.replace(/\r$/, '')
      if (line.startsWith('event:')) type = line.slice(6).trim()
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
    }
    if (!type || dataLines.length === 0) return
    let payload = {}
    try {
      payload = JSON.parse(dataLines.join('\n'))
    } catch {
      payload = { raw: dataLines.join('\n') }
    }
    onEvent(type, payload)
  }

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    // Accept CRLF event boundaries as well as the backend's LF framing.
    buffer = buffer.replace(/\r\n/g, '\n')

    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      if (!block.trim().startsWith(':')) dispatch(block)
      boundary = buffer.indexOf('\n\n')
    }
  }
  if (buffer.trim() && !buffer.trim().startsWith(':')) dispatch(buffer)
}
