import { writable } from 'svelte/store'
import { api } from './api'

/** Creature name (lowercase) → sprite URL. Filled in as names are asked for. */
export const sprites = writable<Record<string, string>>({})
const asked = new Set<string>()

export async function loadSprites(names: string[]) {
  const missing = [...new Set(names)].filter((n) => !asked.has(n))
  if (!missing.length) return
  missing.forEach((n) => asked.add(n))
  try {
    const found = await api.resolveCreatures(missing)
    sprites.update((s) => ({
      ...s,
      ...Object.fromEntries(found.filter((c) => c.image_url).map((c) => [c.name.toLowerCase(), c.image_url!])),
    }))
  } catch {
    missing.forEach((n) => asked.delete(n))   // sprites are decoration; try again next time
  }
}
