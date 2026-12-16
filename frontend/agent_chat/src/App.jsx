import { useRef, useState } from 'react'
import { streamChat } from './sse.js'

const EXAMPLES = [
  'NEU 是什么档位的学校？',
  'CMU 2021 年秋季的申请结果有哪些？',
  'CMU 的录取率是多少？',
  '查看 #708676 的申请详情',
]

let nextId = 1

export default function App() {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const controllerRef = useRef(null)

  const patch = (id, updater) =>
    setMessages((items) => items.map((m) => (m.id === id ? updater(m) : m)))

  const ask = async (question) => {
    const text = question.trim()
    if (!text || busy) return
    setBusy(true)
    setInput('')
    const id = nextId++
    let answer = ''
    setMessages((items) => [
      ...items,
      { id, question: text, answer: '', steps: [], sources: [], uncertainty: null, status: 'streaming', error: null, mode: null, runId: null },
    ])

    const controller = new AbortController()
    controllerRef.current = controller
    try {
      await streamChat(text, {
        signal: controller.signal,
        onEvent: (type, payload) => {
          if (type === 'meta') patch(id, (m) => ({ ...m, runId: payload.run_id, mode: payload.mode }))
          if (type === 'tool_start') patch(id, (m) => ({ ...m, steps: [...m.steps, { name: payload.tool, args: payload.args, running: true }] }))
          if (type === 'tool_end') patch(id, (m) => ({ ...m, steps: [...m.steps.slice(0, -1), { ...m.steps[m.steps.length - 1], ...payload.step, running: false }] }))
          if (type === 'delta') { answer += payload.text; patch(id, (m) => ({ ...m, answer })) }
          if (type === 'sources') patch(id, (m) => ({ ...m, sources: payload.ids || [] }))
          if (type === 'uncertainty') patch(id, (m) => ({ ...m, uncertainty: payload }))
          if (type === 'done') patch(id, (m) => ({ ...m, status: 'done', mode: payload.mode || m.mode }))
          if (type === 'error') patch(id, (m) => ({ ...m, status: 'error', error: payload.message || '未知错误', retryable: payload.retryable }))
        },
      })
    } catch (error) {
      if (error.name === 'AbortError') patch(id, (m) => ({ ...m, status: 'aborted', answer: `${m.answer}\n[已中断]` }))
      else patch(id, (m) => ({ ...m, status: 'error', error: error.message, retryable: true }))
    } finally {
      controllerRef.current = null
      setBusy(false)
    }
  }

  const stop = () => controllerRef.current?.abort()

  return (
    <div className="app">
      <header>
        <h1>留学申请数据助手</h1>
        <p>数据来自 9,191 条申请记录。每个回答都有工具轨迹与来源可查。</p>
      </header>

      <main>
        {messages.length === 0 && (
          <div className="empty">
            <p>试着问：</p>
            <div className="examples">
              {EXAMPLES.map((q) => (
                <button key={q} onClick={() => ask(q)}>{q}</button>
              ))}
            </div>
          </div>
        )}

        {messages.map((m) => (
          <article key={m.id} className="turn">
            <div className="question">{m.question}</div>
            <div className={`answer ${m.status}`}>
              {m.answer ? m.answer : m.status === 'streaming' ? '正在查询…' : ''}
              {m.error && <div className="error">出错：{m.error}{m.retryable ? '（可重试）' : ''}</div>}
            </div>
            {m.uncertainty && (
              <div className={`uncertainty level-${m.uncertainty.level}`}>
                不确定性：{m.uncertainty.level}{m.uncertainty.reason ? ` — ${m.uncertainty.reason}` : ''}
              </div>
            )}
            {m.sources.length > 0 && (
              <div className="sources">
                来源：{m.sources.map((sid) => <span key={sid}>#{sid}</span>)}
              </div>
            )}
            {m.steps.length > 0 && (
              <details className="trace">
                <summary>工具轨迹（{m.steps.length} 步）</summary>
                <ol>
                  {m.steps.map((s, i) => (
                    <li key={i}>
                      <code>{s.name}</code>
                      {s.running ? ' 运行中…' : s.ok ? ` ✓ ${s.duration_ms ?? ''}ms` : ` ✗ ${s.error_code}`}
                      {s.row_count != null && ` · ${s.row_count} 行`}
                      {s.truncated && ' · 已截断'}
                      <div className="args">{JSON.stringify(s.args)}</div>
                    </li>
                  ))}
                </ol>
              </details>
            )}
            <div className="meta">
              {m.mode && `模式：${m.mode}`}
              {m.runId && ` · run ${m.runId.slice(0, 8)}`}
            </div>
            {m.status === 'error' && (
              <button className="retry" onClick={() => ask(m.question)}>重试</button>
            )}
          </article>
        ))}
      </main>

      <footer>
        <form
          onSubmit={(event) => { event.preventDefault(); ask(input) }}
        >
          <input
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder={busy ? '回答中…' : '问一个关于申请数据的问题'}
            disabled={busy}
          />
          {busy ? (
            <button type="button" onClick={stop}>停止</button>
          ) : (
            <button type="submit" disabled={!input.trim()}>发送</button>
          )}
        </form>
      </footer>
    </div>
  )
}
