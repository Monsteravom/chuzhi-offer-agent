import { describe, expect, it, vi } from 'vitest'
import { fetchRecord, fetchRun } from './api.js'

describe('api client', () => {
  it('fetches runs and records with encoded ids', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ run: { status: 'ok' }, steps: [] }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ found: true, record: { id: 7 } }) })
    vi.stubGlobal('fetch', fetchMock)
    const signal = new AbortController().signal

    const run = await fetchRun('run/1', { signal })
    const record = await fetchRecord(7)

    expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/runs/run%2F1', { signal })
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/records/7', { signal: undefined })
    expect(run.steps).toEqual([])
    expect(record.record.id).toBe(7)
  })

  it('throws descriptive errors for non-ok responses', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce({ ok: false, status: 404 })
        .mockResolvedValueOnce({ ok: false, status: 500 }),
    )

    await expect(fetchRun('abc')).rejects.toThrow('run abc: HTTP 404')
    await expect(fetchRecord(99)).rejects.toThrow('record 99: HTTP 500')
  })
})
