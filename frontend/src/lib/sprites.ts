import { writable } from 'svelte/store'
import { api } from './api'

/** Creature name (lowercase) → sprite URL. Filled in as names are asked for. */
export const sprites = writable<Record<string, string>>({})
const asked = new Set<string>()
let queue: string[] = []

/** Ask for one creature's sprite. Names asked for together go in one request. */
export function wantSprite(name: string) {
  if (asked.has(name)) return
  asked.add(name)
  if (!queue.length) setTimeout(fetchQueued)
  queue.push(name)
}

async function fetchQueued() {
  const names = queue
  queue = []
  try {
    const found = await api.resolveCreatures(names)
    sprites.update((s) => ({
      ...s,
      ...Object.fromEntries(found.filter((c) => c.image_url).map((c) => [c.name.toLowerCase(), c.image_url!])),
    }))
  } catch {
    names.forEach((n) => asked.delete(n))   // sprites are decoration; try again next time
  }
}
