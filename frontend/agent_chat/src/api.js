/** Small read-only API client for the trace and record-detail endpoints. */

export async function fetchRun(runId, { signal } = {}) {
  const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`, { signal })
  if (!response.ok) throw new Error(`run ${runId}: HTTP ${response.status}`)
  return response.json()
}

export async function fetchRecord(recordId, { signal } = {}) {
  const response = await fetch(`/api/records/${encodeURIComponent(recordId)}`, { signal })
  if (!response.ok) throw new Error(`record ${recordId}: HTTP ${response.status}`)
  return response.json()
}
