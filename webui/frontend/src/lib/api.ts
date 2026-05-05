export interface VideoRecord {
  name: string
  dungeon: string
  party: string
  level: number | null
  tags: string[]
  notes: string
  status: Record<string, string>
}

export interface TaskSnapshot {
  task_id: string
  video: string
  step: string
  cmd: string
  status: string
  started_at: number
  ended_at: number | null
  returncode: number | null
  log: string[]
}

const base = '/api'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(base + path, init)
  if (!res.ok) {
    const body = await res.text().catch(() => '')
    throw new Error(`${res.status} ${res.statusText}: ${body}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  videos: () => request<VideoRecord[]>('/videos'),
  video: (name: string) => request<VideoRecord>(`/videos/${encodeURIComponent(name)}`),
  steps: () => request<string[]>('/steps'),
  updateTags: (name: string, patch: Partial<Pick<VideoRecord, 'dungeon' | 'party' | 'level' | 'tags' | 'notes'>>) =>
    request<VideoRecord>(`/videos/${encodeURIComponent(name)}/tags`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),
  runStep: (name: string, step: string) =>
    request<{ task_id: string; status: string }>(`/videos/${encodeURIComponent(name)}/run/${step}`, {
      method: 'POST',
    }),
  task: (id: string) => request<TaskSnapshot>(`/tasks/${id}`),
  cancelTask: (id: string) =>
    request<{ task_id: string; signalled: boolean }>(`/tasks/${id}/cancel`, { method: 'POST' }),
}
