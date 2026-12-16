import { useRef, useState } from 'react'
import { streamChat } from './sse.js'
import { fetchRecord, fetchRun } from './api.js'

const EXAMPLES = [
  'NEU 是什么档位的学校？',
  'CMU 2021 年秋季的申请结果有哪些？',
  'CMU 的录取率是多少？',
  '查看 #708676 的申请详情',
]

let nextId = 1

/** Normalize a step from the run endpoint into the display shape. */
function normalizeRunStep(step) {
  return {
    name: step.tool_name,
    args: step.args,
    ok: step.ok,
    duration_ms: step.duration_ms,
    row_count: step.row_count,
    truncated: step.truncated,
    error_code: step.error_code,
    summary: step.summary,
    running: false,
  }
}

export default function App() {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const controllerRef = useRef(null)

  const patch = (id, updater) =>
    setMessages((items) => items.map((m) => (m.id === id ? updater(m) : m)))

  const verifyTrace = async (id, runId) => {
    patch(id, (m) => ({ ...m, traceCheck: { status: 'checking' } }))
    try {
      const { steps } = await fetchRun(runId)
      const authoritative = steps.map(normalizeRunStep)
      patch(id, (m) => {
        const streamed = m.steps.map((s) => s.name)
        const recorded = authoritative.map((s) => s.name)
        const same =
          streamed.length === recorded.length &&
          streamed.every((name, index) => name === recorded[index])
        return {
          ...m,
          steps: authoritative,
          traceCheck: {
            status: same ? 'verified' : 'mismatch',
            count: authoritative.length,
          },
        }
      })
    } catch (error) {
      patch(id, (m) => ({ ...m, traceCheck: { status: 'unavailable', error: error.message } }))
    }
  }

  const pollRunStatus = (id, runId, attempt = 0) => {
    fetchRun(runId)
      .then((run) => {
        patch(id, (m) => ({ ...m, runStatus: run.run.status }))
        // Cancellation is detected by the server on its next stream write
        // (heartbeat), so keep polling until the status settles.
        if (run.run.status === 'running' && attempt < 10) {
          setTimeout(() => pollRunStatus(id, runId, attempt + 1), 1500)
        }
      })
      .catch(() => {})
  }

  const openRecord = async (id, recordId) => {
    patch(id, (m) => ({
      ...m,
      recordDetails: { ...(m.recordDetails || {}), [recordId]: { status: 'loading' } },
    }))
    try {
      const data = await fetchRecord(recordId)
      patch(id, (m) => ({
        ...m,
        recordDetails: { ...(m.recordDetails || {}), [recordId]: { status: 'ok', data } },
      }))
    } catch (error) {
      patch(id, (m) => ({
        ...m,
        recordDetails: {
          ...(m.recordDetails || {}),
          [recordId]: { status: 'error', error: error.message },
        },
      }))
    }
  }

  const ask = async (question) => {
    const text = question.trim()
    if (!text || busy) return
    setBusy(true)
    setInput('')
    const id = nextId++
    let answer = ''
    let runId = null
    const slowTimer = setTimeout(() => {
      patch(id, (m) => (m.status === 'streaming' ? { ...m, slow: true } : m))
    }, 4000)
    setMessages((items) => [
      ...items,
      {
        id,
        question: text,
        answer: '',
        steps: [],
        sources: [],
        uncertainty: null,
        status: 'streaming',
        error: null,
        mode: null,
        runId: null,
        traceCheck: null,
        recordDetails: {},
      },
    ])

    const controller = new AbortController()
    controllerRef.current = controller
    try {
      await streamChat(text, {
        signal: controller.signal,
        onEvent: (type, payload) => {
          if (type === 'meta') {
            runId = payload.run_id
            patch(id, (m) => ({ ...m, runId, mode: payload.mode }))
          }
          if (type === 'tool_start')
            patch(id, (m) => ({
              ...m,
              steps: [...m.steps, { name: payload.tool, args: payload.args, running: true }],
            }))
          if (type === 'tool_end')
            patch(id, (m) => ({
              ...m,
              steps: [
                ...m.steps.slice(0, -1),
                { ...m.steps[m.steps.length - 1], ...payload.step, running: false },
              ],
            }))
          if (type === 'delta') {
            answer += payload.text
            patch(id, (m) => ({ ...m, answer }))
          }
          if (type === 'sources') patch(id, (m) => ({ ...m, sources: payload.ids || [] }))
          if (type === 'uncertainty') patch(id, (m) => ({ ...m, uncertainty: payload }))
          if (type === 'done') {
            patch(id, (m) => ({ ...m, status: 'done', mode: payload.mode || m.mode }))
            verifyTrace(id, payload.run_id)
          }
          if (type === 'error')
            patch(id, (m) => ({
              ...m,
              status: 'error',
              error: payload.message || '未知错误',
              retryable: payload.retryable,
            }))
        },
      })
    } catch (error) {
      if (error.name === 'AbortError') {
        patch(id, (m) => ({ ...m, status: 'aborted', answer: `${m.answer}\n[已中断]` }))
        // Show the server-side truth: aborted runs must read 'cancelled'.
        if (runId) pollRunStatus(id, runId)
      } else patch(id, (m) => ({ ...m, status: 'error', error: error.message, retryable: true }))
    } finally {
      clearTimeout(slowTimer)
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
                <button key={q} onClick={() => ask(q)}>
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((m) => (
          <article key={m.id} className="turn">
            <div className="question">{m.question}</div>
            <div className={`answer ${m.status}${m.status === 'streaming' && m.slow ? ' slow' : ''}`}>
              {m.answer
                ? m.answer
                : m.status === 'streaming'
                  ? m.slow
                    ? '仍在处理…（响应较慢，可继续等待或中断）'
                    : '正在查询…'
                  : ''}
              {m.error && (
                <div className="error">
                  出错：{m.error}
                  {m.retryable ? '（可重试）' : ''}
                </div>
              )}
            </div>

            {m.uncertainty && (
              <div className={`uncertainty level-${m.uncertainty.level}`}>
                <span className="badge">不确定性 {m.uncertainty.level}</span>
                {m.uncertainty.reason && <span className="reason">{m.uncertainty.reason}</span>}
              </div>
            )}

            {m.sources.length > 0 && (
              <div className="sources">
                <span className="sources-label">来源：</span>
                {m.sources.map((sid) => (
                  <button key={sid} className="source-chip" onClick={() => openRecord(m.id, sid)}>
                    #{sid}
                  </button>
                ))}
              </div>
            )}

            {m.sources.map((sid) => {
              const detail = m.recordDetails?.[sid]
              if (!detail) return null
              if (detail.status === 'loading') return <div key={sid} className="record-card">正在读取 #{sid}…</div>
              if (detail.status === 'error')
                return (
                  <div key={sid} className="record-card error">
                    #{sid} 读取失败：{detail.error}
                  </div>
                )
              const r = detail.data.record
              const school = detail.data.school_match
              return (
                <div key={sid} className="record-card">
                  <div className="record-head">
                    <strong>申请记录 #{r.id}</strong>
                    <span className={`result-tag result-${r.application_result}`}>{r.application_result}</span>
                  </div>
                  <div>申请学校：{r.school_name} → {school.standard_name || (school.needs_review ? '待复核（歧义未裁定）' : '未解析')}
                    {school.rank_band ? `（${school.rank_band}）` : ''}</div>
                  <div>项目：{r.specific_program_name || '未填'} · {r.degree} / {r.major}</div>
                  <div>年份：{r.admission_year} {r.admission_semester || ''} · 本科：{r.undergraduate_school_name || '未填'}</div>
                  <div className="muted">T {r.t_individual_total || '未填'} · G {r.g_individual_total || '未填'}</div>
                </div>
              )
            })}

            {m.steps.length > 0 && (
              <details className="trace">
                <summary>
                  工具轨迹（{m.steps.length} 步）
                  {m.traceCheck?.status === 'verified' && (
                    <span className="check ok">与运行记录一致 ✓ {m.traceCheck.count} 步</span>
                  )}
                  {m.traceCheck?.status === 'checking' && <span className="check">核对中…</span>}
                  {m.traceCheck?.status === 'mismatch' && (
                    <span className="check bad">与运行记录不一致，已按记录显示</span>
                  )}
                  {m.traceCheck?.status === 'unavailable' && (
                    <span className="check">未能核对运行记录</span>
                  )}
                </summary>
                <ol>
                  {m.steps.map((s, i) => (
                    <li key={i} className={s.ok === false ? 'failed' : ''}>
                      <code>{s.name}</code>
                      {s.running ? (
                        ' 运行中…'
                      ) : s.ok ? (
                        ` ✓ ${s.duration_ms ?? ''}ms`
                      ) : (
                        ` ✗ ${s.error_code}${s.retryable ? '（可重试）' : ''}`
                      )}
                      {s.row_count != null && ` · ${s.row_count} 行`}
                      {s.truncated && <span className="tag">已截断</span>}
                      {s.summary && <span className="summary"> — {s.summary}</span>}
                      <div className="args">{JSON.stringify(s.args)}</div>
                    </li>
                  ))}
                </ol>
              </details>
            )}

            <div className="meta">
              {m.mode && `模式：${m.mode}`}
              {m.runId && ` · run ${m.runId.slice(0, 8)}`}
              {m.runStatus && ` · 运行状态：${m.runStatus}`}
            </div>
            {m.status === 'error' && (
              <button className="retry" onClick={() => ask(m.question)}>
                重试
              </button>
            )}
          </article>
        ))}
      </main>

      <footer>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            ask(input)
          }}
        >
          <input
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder={busy ? '回答中…' : '问一个关于申请数据的问题'}
            disabled={busy}
          />
          {busy ? (
            <button type="button" onClick={stop}>
              停止
            </button>
          ) : (
            <button type="submit" disabled={!input.trim()}>
              发送
            </button>
          )}
        </form>
      </footer>
    </div>
  )
}
