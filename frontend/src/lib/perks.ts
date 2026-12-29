/** Weapon perks as the build stores them, to and from the wiki's perk table. */

import type { WeaponEntry } from './api'

/** The chosen perks as the build stores them: "T{tierIdx}:{perkText}", which
 *  survives the same text appearing in different tiers. */
export function perkEntries(w: WeaponEntry, sel: Record<number, number>): string[] {
  return Object.entries(sel)
    .sort((a, b) => +a[0] - +b[0])
    .map(([t, p]) => {
      const text = w.proficiency[+t]?.[p]?.text
      return text ? `T${t}:${text}` : ''
    })
    .filter(Boolean)
}

/** The weapon with those perks selected. The game lets a perk be swapped for
 *  one the weapon doesn't list, so an unlisted one is added to its tier. */
export function withPerks(w: WeaponEntry, entries: string[], allowSwapped = true) {
  const tiers = w.proficiency.map(t => [...t])
  const sel: Record<number, number> = {}
  for (const entry of entries) {
    const m = entry.match(/^T(\d+):(.+)$/)
    if (m) {
      const tier = tiers[+m[1]]
      if (!tier) continue
      let idx = tier.findIndex(p => p.text === m[2])
      if (idx < 0 && allowSwapped) {
        idx = tier.push({ text: m[2], img: '', small_img: '', title: 'Swapped perk', swapped: true }) - 1
      }
      if (idx >= 0) sel[+m[1]] = idx
    } else {
      // Legacy plain text: match first occurrence across all tiers
      const t = tiers.findIndex((tier, i) => !(i in sel) && tier.some(p => p.text === entry))
      if (t >= 0) sel[t] = tiers[t].findIndex(p => p.text === entry)
    }
  }
  return { weapon: { ...w, proficiency: tiers }, sel }
}
