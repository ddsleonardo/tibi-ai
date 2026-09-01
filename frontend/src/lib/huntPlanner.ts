// Hunt Planner element-effectiveness logic.
// Ported from the elysia project; field names match the /api/creatures payload
// (snake_case, modifiers as percentages: 100 = neutral, 0 = immune, null = unknown).

export const ELEMENTS = ['fire', 'ice', 'energy', 'earth', 'holy', 'death', 'physical'] as const
export type Element = (typeof ELEMENTS)[number]

export interface CreatureModifiers {
  name: string
  hp: number | null
  exp: number | null
  bestiary_class: string | null
  image_url: string | null
  mod_fire: number | null
  mod_ice: number | null
  mod_energy: number | null
  mod_earth: number | null
  mod_holy: number | null
  mod_death: number | null
  mod_physical: number | null
}

export interface SelectedCreature {
  creature: CreatureModifiers
  proportion: number // any positive number (relative weight)
}

export interface ElementResult {
  element: Element
  /** Weighted average modifier across all selected creatures */
  weightedMod: number
  /** True if any creature in the selection is fully immune (mod = 0) */
  hasImmunity: boolean
  /** Creatures that are immune to this element */
  immuneCreatures: string[]
}

export function getMod(creature: CreatureModifiers, element: Element): number | null {
  return creature[`mod_${element}` as keyof CreatureModifiers] as number | null
}

export function analyzeElements(selection: SelectedCreature[]): ElementResult[] {
  if (selection.length === 0) return []

  return ELEMENTS.map((element) => {
    let weightedSum = 0
    let totalUsedWeight = 0
    const immuneCreatures: string[] = []

    for (const { creature, proportion } of selection) {
      const mod = getMod(creature, element)
      if (mod === null) continue // unknown — skip

      if (mod === 0) immuneCreatures.push(creature.name)

      weightedSum += mod * proportion
      totalUsedWeight += proportion
    }

    const weightedMod = totalUsedWeight > 0 ? weightedSum / totalUsedWeight : 100

    return {
      element,
      weightedMod,
      hasImmunity: immuneCreatures.length > 0,
      immuneCreatures,
    }
  }).sort((a, b) => {
    // Highest modifier first (most weakness = most damage dealt).
    // Elements with full immunity on any creature sink to the bottom.
    if (a.hasImmunity !== b.hasImmunity) return a.hasImmunity ? 1 : -1
    return b.weightedMod - a.weightedMod
  })
}
