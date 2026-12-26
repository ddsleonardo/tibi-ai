import { readable } from 'svelte/store'
import { api, type TaskSnapshot } from './api'

export interface Live {
  /** Every task the backend knows of, newest first, without logs. */
  tasks: TaskSnapshot[]
  online: boolean
}

const POLL_MS = 1000
// A backend reload drops a poll or two; only a longer silence is worth a warning.
const MISSES_ALLOWED = 3

/** What the backend is doing right now. Every page reads this one feed. */
export const live = readable<Live>({ tasks: [], online: true }, (_, update) => {
  let misses = 0
  let stopped = false
  let timer: ReturnType<typeof setTimeout>

  async function poll() {
    try {
      const tasks = await api.allTasks()
      misses = 0
      if (!stopped) update(() => ({ tasks, online: true }))
    } catch {
      misses++
      if (!stopped && misses > MISSES_ALLOWED) update(() => ({ tasks: [], online: false }))
    }
    if (!stopped) timer = setTimeout(poll, POLL_MS)
  }

  poll()
  return () => { stopped = true; clearTimeout(timer) }
})
