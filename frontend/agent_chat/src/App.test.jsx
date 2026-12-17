import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.jsx'
import { streamChat } from './sse.js'
import { fetchRecord, fetchRun } from './api.js'

vi.mock('./sse.js', () => ({ streamChat: vi.fn() }))
vi.mock('./api.js', () => ({ fetchRun: vi.fn(), fetchRecord: vi.fn() }))

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

/** Queue one mocked streamChat call and expose its onEvent + completion. */
function startStream() {
  let onEvent
  const request = deferred()
  streamChat.mockImplementationOnce((question, options) => {
    onEvent = options.onEvent
    options.signal?.addEventListener('abort', () => {
      const error = new Error('The operation was aborted')
      error.name = 'AbortError'
      request.reject(error)
    })
    return request.promise
  })
  return {
    emit: async (type, payload) => {
      await act(async () => {
        onEvent?.(type, payload)
      })
    },
    finish: async () => {
      await act(async () => {
        request.resolve()
        await Promise.resolve()
      })
    },
  }
}

function clickExample(name = 'NEU 是什么档位的学校？') {
  fireEvent.click(screen.getByRole('button', { name }))
}

beforeEach(() => {
  streamChat.mockReset()
  fetchRun.mockResolvedValue({ run: { status: 'ok' }, steps: [] })
  fetchRecord.mockResolvedValue({ found: false, record: null })
})

describe('Agent chat UI', () => {
  it('renders the empty state, validates input and shows the loading state', async () => {
    const stream = startStream()
    render(<App />)

    expect(screen.getByText('试着问：')).toBeInTheDocument()
    const send = screen.getByRole('button', { name: '发送' })
    expect(send).toBeDisabled()

    const input = screen.getByPlaceholderText('问一个关于申请数据的问题')
    fireEvent.change(input, { target: { value: '   ' } })
    expect(send).toBeDisabled()
    fireEvent.change(input, { target: { value: '列出 NEU 的申请记录' } })
    expect(send).toBeEnabled()

    fireEvent.click(send)

    expect(await screen.findByText('正在查询…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '停止' })).toBeInTheDocument()
    expect(screen.getByPlaceholderText('回答中…')).toBeDisabled()
    expect(screen.queryByText('试着问：')).not.toBeInTheDocument()
    expect(streamChat).toHaveBeenCalledWith(
      '列出 NEU 的申请记录',
      expect.objectContaining({
        onEvent: expect.any(Function),
        signal: expect.any(AbortSignal),
      }),
    )

    await stream.finish()
    expect(await screen.findByRole('button', { name: '发送' })).toBeInTheDocument()
  })

  it('streams answer deltas, tool trace, sources, uncertainty and verifies the run record', async () => {
    fetchRun.mockResolvedValue({
      run: { status: 'ok' },
      steps: [
        {
          step_no: 1,
          tool_name: 'resolve_school_name',
          args: { raw_name: 'NEU' },
          ok: true,
          duration_ms: 12,
          row_count: null,
          truncated: false,
          error_code: null,
          summary: 'Northeastern University method=alias review=False',
        },
      ],
    })
    const stream = startStream()
    render(<App />)
    clickExample()

    await stream.emit('meta', { run_id: 'run-12345678', mode: 'fallback' })
    await stream.emit('tool_start', { tool: 'resolve_school_name', args: { raw_name: 'NEU' } })
    expect(screen.getByText(/运行中…/)).toBeInTheDocument()

    await stream.emit('tool_end', {
      step_no: 1,
      step: {
        tool: 'resolve_school_name',
        args: { raw_name: 'NEU' },
        ok: true,
        duration_ms: 12,
        row_count: null,
        truncated: false,
        error_code: null,
        summary: 'Northeastern University method=alias review=False',
      },
    })
    await stream.emit('delta', { text: 'NEU → ' })
    await stream.emit('delta', { text: 'Northeastern University' })
    await stream.emit('sources', { ids: [708676] })
    await stream.emit('uncertainty', { level: 'low', reason: '精确匹配' })

    expect(screen.getByText('NEU → Northeastern University')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '#708676' })).toBeInTheDocument()
    expect(screen.getByText('不确定性 low')).toBeInTheDocument()
    expect(screen.getByText('精确匹配')).toBeInTheDocument()

    await stream.emit('done', { run_id: 'run-12345678', mode: 'fallback' })
    await stream.finish()

    await waitFor(() =>
      expect(screen.getByText(/与运行记录一致 ✓ 1 步/)).toBeInTheDocument(),
    )
    expect(fetchRun).toHaveBeenCalledWith('run-12345678')
    expect(screen.getByText(/模式：fallback/)).toBeInTheDocument()
    expect(screen.getByText(/run run-1234/)).toBeInTheDocument()
    expect(screen.getByText(/工具轨迹（1 步）/)).toBeInTheDocument()
    expect(screen.getByText('resolve_school_name')).toBeInTheDocument()
    expect(screen.getByText('{"raw_name":"NEU"}')).toBeInTheDocument()
    expect(screen.getByText(/Northeastern University method=alias/)).toBeInTheDocument()
  })

  it('loads source record cards with missing-field fallbacks and reports fetch errors', async () => {
    const stream = startStream()
    render(<App />)
    clickExample()
    await stream.emit('meta', { run_id: 'run-detail', mode: 'fallback' })
    await stream.emit('sources', { ids: [708676] })
    await stream.emit('done', { run_id: 'run-detail', mode: 'fallback' })
    await stream.finish()

    const chip = await screen.findByRole('button', { name: '#708676' })
    const first = deferred()
    fetchRecord.mockReturnValueOnce(first.promise)
    fireEvent.click(chip)
    expect(await screen.findByText('正在读取 #708676…')).toBeInTheDocument()

    await act(async () => {
      first.resolve({
        found: true,
        record: {
          id: 708676,
          school_name: 'CMU',
          application_result: 'AD无奖',
          specific_program_name: null,
          degree: 'MS',
          major: 'CS',
          admission_year: '2021',
          admission_semester: 'Fall',
          undergraduate_school_name: null,
          t_individual_total: null,
          g_individual_total: null,
        },
        school_match: { standard_name: null, needs_review: true, rank_band: null },
      })
    })

    expect(await screen.findByText('申请记录 #708676')).toBeInTheDocument()
    expect(screen.getByText(/待复核（歧义未裁定）/)).toBeInTheDocument()
    expect(screen.getByText(/项目：未填 · MS \/ CS/)).toBeInTheDocument()
    expect(screen.getByText(/T 未填 · G 未填/)).toBeInTheDocument()

    const second = deferred()
    fetchRecord.mockReturnValueOnce(second.promise)
    fireEvent.click(chip)
    await act(async () => {
      second.reject(new Error('HTTP 500'))
    })
    expect(await screen.findByText('#708676 读取失败：HTTP 500')).toBeInTheDocument()
  })

  it('shows a retryable error event and retries the same question', async () => {
    const stream = startStream()
    render(<App />)
    clickExample()
    await stream.emit('error', { message: 'HTTP 500', retryable: true })
    await stream.finish()

    expect(await screen.findByText(/出错：HTTP 500（可重试）/)).toBeInTheDocument()
    const second = startStream()
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    await waitFor(() => expect(streamChat).toHaveBeenCalledTimes(2))
    expect(streamChat).toHaveBeenLastCalledWith('NEU 是什么档位的学校？', expect.any(Object))
    expect(screen.getAllByText('NEU 是什么档位的学校？').length).toBeGreaterThanOrEqual(2)

    await second.emit('meta', { run_id: 'run-2', mode: 'fallback' })
    await second.finish()
  })

  it('aborts an in-flight stream and shows the server-side cancelled status', async () => {
    fetchRun.mockResolvedValue({ run: { status: 'cancelled' }, steps: [] })
    const stream = startStream()
    render(<App />)
    clickExample('CMU 的录取率是多少？')

    await stream.emit('meta', { run_id: 'run-abort', mode: 'fallback' })
    await stream.emit('delta', { text: '部分回答' })
    fireEvent.click(screen.getByRole('button', { name: '停止' }))

    await waitFor(() =>
      expect(screen.getByText(/部分回答/).textContent).toContain('[已中断]'),
    )
    await waitFor(() =>
      expect(screen.getByText(/运行状态：cancelled/)).toBeInTheDocument(),
    )
    expect(fetchRun).toHaveBeenCalledWith('run-abort')
    expect(screen.getByRole('button', { name: '发送' })).toBeInTheDocument()
  })

  it('shows the slow-response hint after four seconds while still cancellable', async () => {
    vi.useFakeTimers()
    const stream = startStream()
    render(<App />)
    clickExample('CMU 的录取率是多少？')

    expect(screen.getByText('正在查询…')).toBeInTheDocument()
    act(() => {
      vi.advanceTimersByTime(4000)
    })
    expect(
      screen.getByText('仍在处理…（响应较慢，可继续等待或中断）'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '停止' })).toBeInTheDocument()

    await stream.emit('meta', { run_id: 'run-slow', mode: 'fallback' })
    await stream.finish()
    expect(screen.getByRole('button', { name: '发送' })).toBeInTheDocument()
    vi.useRealTimers()
  })

  it('renders an empty-result answer with uncertainty and no sources section', async () => {
    const stream = startStream()
    render(<App />)
    clickExample()

    await stream.emit('meta', { run_id: 'run-empty', mode: 'fallback' })
    await stream.emit('delta', { text: '没有找到符合条件的申请记录。' })
    await stream.emit('sources', { ids: [] })
    await stream.emit('uncertainty', {
      level: 'medium',
      reason: '查询无结果：可能是该写法未出现或筛选过窄',
    })
    await stream.emit('done', { run_id: 'run-empty', mode: 'fallback' })
    await stream.finish()

    expect(screen.getByText('没有找到符合条件的申请记录。')).toBeInTheDocument()
    expect(screen.getByText('不确定性 medium')).toBeInTheDocument()
    expect(screen.getByText(/查询无结果/)).toBeInTheDocument()
    expect(screen.queryByText('来源：')).not.toBeInTheDocument()
    await waitFor(() => expect(fetchRun).toHaveBeenCalledWith('run-empty'))
  })

  it('renders failed tool steps and reconciles a mismatched trace from the run record', async () => {
    fetchRun.mockResolvedValue({
      run: { status: 'ok' },
      steps: [
        {
          step_no: 1,
          tool_name: 'search_offers',
          args: { filters: { school: 'NEU' } },
          ok: true,
          duration_ms: 8,
          row_count: 10,
          truncated: true,
          error_code: null,
          summary: 'total=403 returned=10',
        },
      ],
    })
    const stream = startStream()
    render(<App />)
    clickExample()

    await stream.emit('meta', { run_id: 'run-mismatch', mode: 'fallback' })
    await stream.emit('tool_start', { tool: 'resolve_school_name', args: { raw_name: 'NEU' } })
    await stream.emit('tool_end', {
      step_no: 1,
      step: {
        tool: 'resolve_school_name',
        args: { raw_name: 'NEU' },
        ok: false,
        duration_ms: 5,
        row_count: null,
        truncated: false,
        error_code: 'TOOL_TIMEOUT',
        summary: 'TOOL_TIMEOUT: tool timed out',
      },
    })
    expect(screen.getByText(/✗ TOOL_TIMEOUT/)).toBeInTheDocument()

    await stream.emit('done', { run_id: 'run-mismatch', mode: 'fallback' })
    await stream.finish()

    await waitFor(() =>
      expect(screen.getByText('与运行记录不一致，已按记录显示')).toBeInTheDocument(),
    )
    expect(screen.getByText('search_offers')).toBeInTheDocument()
    expect(screen.getByText('已截断')).toBeInTheDocument()
    expect(screen.queryByText('resolve_school_name')).not.toBeInTheDocument()
  })
})
