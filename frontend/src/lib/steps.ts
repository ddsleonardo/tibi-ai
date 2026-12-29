import type { TaskSnapshot } from './api'

/** How each pipeline step is presented. Keys are the backend's step ids. */
export const STEP_INFO: Record<string, { label: string; about: string; optional?: true }> = {
  calibrate:         { label: 'Calibrate',      about: 'Find the chat panes and game windows' },
  frame_harvest:     { label: 'Harvest frames', about: 'Save each frame where the chat changed' },
  overlap_crops:     { label: 'Crop new lines', about: 'Keep only the lines not seen before' },
  ocr_sample:        { label: 'OCR sample',     about: 'Read a few frames as a check and find new words to teach the OCR', optional: true },
  run_ocr:           { label: 'Read text',      about: 'Turn the cropped lines into text' },
  postprocess:       { label: 'Parse messages', about: 'Sort lines into battle, spell and loot logs. Starts by itself after Read text' },
  damage_summary:    { label: 'Damage summary', about: 'Attribute every hit and build the report' },
  loot_summary:      { label: 'Loot summary',   about: 'Count and price the drops' },
  equipment:         { label: 'Equipment', about: 'Read worn items and imbuements' },
  proficiency:       { label: 'Weapon proficiency', about: 'Read the weapon and its perks' },
}

export const stepLabel = (step: string) => STEP_INFO[step]?.label ?? step.replaceAll('_', ' ')

/** "Harvest frames 45%", or "Calibrate…" for a step that reports no progress. */
export const runningLabel = (t: TaskSnapshot) =>
  stepLabel(t.step) + (t.progress ? ` ${t.progress.percent}%` : '…')

/** The steps a video has to go through to count as fully processed. */
export const requiredSteps = (steps: string[]) => steps.filter((s) => !STEP_INFO[s]?.optional)

export const isAnalysed = (status: Record<string, string>) => status.damage_summary === 'done'
