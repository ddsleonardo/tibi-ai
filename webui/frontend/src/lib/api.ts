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

export interface Region {
  x: number
  y: number
  w: number
  h: number
}

export interface OcrSampleLine {
  text: string
  has_timestamp: boolean
  is_continuation: boolean
}

export interface OcrSampleFrame {
  frame_no: number
  video_timestamp: string
  lines: OcrSampleLine[]
  frame_image: string
  frame_image_url: string
  warnings: string[]
}

export interface BuildConfig {
  vocation: string
  level: number | null
  skill: number | null
  magic_level: number | null
  weapon: string
  crit_chance: number
  crit_damage: number
  perks: string[]
  bounty_bonus: number
  prey_bonus: number
  proficiency_locked: boolean
}

export interface ProficiencyDetection {
  detected:      boolean
  weapon?:       string          // canonical weapon name (matched)
  perks?:        string[]        // "T{tier}:{canonical text}" — ready for build.perks
  weapon_ratio?: number
  event_count?:  number
  raw?:          { weapon: string; perks: { column: number; text: string }[] }
  matches?:      { column: number; text: string; ratio: number; ocr: string }[]
}

export interface ProficiencyPerk {
  text:      string
  img:       string
  small_img: string
  title:     string
}

export interface WeaponEntry {
  name:        string
  proficiency: ProficiencyPerk[][]  // up to 7 tiers, each an array of perks
}

export interface GlyphMatchItem {
  phrase: string
  score: number
  image_url: string | null
}

export interface GlyphMatchesResult {
  matched: GlyphMatchItem[]
  blacklisted: string[]
}

export type { CreatureModifiers } from './huntPlanner'
import type { CreatureModifiers } from './huntPlanner'

export interface HuntingPlace {
  name: string
  city: string | null
}

export interface HuntPresetCreature {
  name:  string
  count: number
}

export interface HuntPreset {
  name:          string
  hunting_place: string | null
  creatures:     HuntPresetCreature[]
}

export interface BazaarIngredient {
  name: string
  qty:  number
}

export interface BazaarItem {
  name:        string
  contents:    string
  ingredients: BazaarIngredient[]
}

export interface WebUiInputNeeded {
  WEBUI_INPUT_NEEDED: 'player_pick' | 'entity_classify' | 'modifiers' | 'summons'
  candidates?: [string, number][]          // player_pick
  unclassified?: { name: string; count: number }[]  // entity_classify
  creatures?: string[]                     // summons
}

// ── Battle report ────────────────────────────────────────────────────────

export interface ReportTile { k: string; v: string }

export interface AttributionItem { name: string; type: string; count: number; pct: number }

export interface CritRow { name: string; type: string; rate: number; count: number }

export interface CharmProc {
  charm: string; creature: string; num: number; denom: number; unit: string; rate: number
}

export interface DistSeries { label: string; values: number[]; meta?: (string | number)[][] }

export interface DistData {
  yaxis?: string; xaxis?: string; kind?: string; meta_keys?: string[]; series: DistSeries[]
}

export interface PlayerReport {
  raw: string
  name: string
  hits: number
  tiles: ReportTile[]
  recovery: { hp_total: number; mana_total: number; hp_per_min: number; mana_per_min: number }
  attribution: { items: AttributionItem[]; total: number }
  crit_source: CritRow[] | null
  crit_creature: CritRow[] | null
  charm_procs: CharmProc[] | null
  dist: Record<string, DistData | null>
}

export interface ReportMeta {
  stem: string
  title: string
  t_start: string
  t_end: string
  duration_s: number | null
  full_t_start: string
  full_t_end: string
  fmin: number
  fmax: number
  windowed: boolean
  window: { start: number | null; end: number | null }
  n_players: number
}

export interface Timeline {
  frames: number[]
  labels: string[]
  fmin: number
  fmax: number
  series: { player: string; values: number[] }[]
}

export interface LootCreature {
  creature: string
  kills: number
  items: { item: string; drops: number; drop_rate: number; avg_count: number; total: number }[]
}

export interface BattleReportData {
  ready: boolean
  reason?: string
  meta: ReportMeta
  overview: { tiles: ReportTile[]; damage_share: { player: string; damage: number; pct: number }[] }
  timeline: Timeline
  kills: { per_creature: { creature: string; kills: number }[] }
  players: PlayerReport[]
  loot: LootCreature[]
}

export interface DamageInstance {
  frame: number
  game_time: string | null
  player: string
  creature: string | null
  source: string
  amount: number
  damage_id: number | null
  kill: boolean
  mods: string
}

export interface InstancesData {
  ready: boolean
  reason?: string
  rows: DamageInstance[]
  count?: number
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

function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export const api = {
  videos: () => request<VideoRecord[]>('/videos'),
  video: (name: string) => request<VideoRecord>(`/videos/${encodeURIComponent(name)}`),
  steps: () => request<string[]>('/steps'),
  report: (name: string, range?: { start: number; end: number }) => {
    const qs = range ? `?start=${Math.round(range.start)}&end=${Math.round(range.end)}` : ''
    return request<BattleReportData>(`/videos/${encodeURIComponent(name)}/report${qs}`)
  },
  instances: (name: string, range?: { start: number; end: number }) => {
    const qs = range ? `?start=${Math.round(range.start)}&end=${Math.round(range.end)}` : ''
    return request<InstancesData>(`/videos/${encodeURIComponent(name)}/instances${qs}`)
  },
  frameUrl: (name: string, frame: number, w?: number) =>
    `${base}/videos/${encodeURIComponent(name)}/frame/${frame}${w ? `?w=${w}` : ''}`,
  updateTags: (name: string, patch: Partial<Pick<VideoRecord, 'dungeon' | 'party' | 'level' | 'tags' | 'notes'>>) =>
    request<VideoRecord>(`/videos/${encodeURIComponent(name)}/tags`, json('PUT', patch)),
  runStep: (name: string, step: string, opts?: { bgExtend?: number }) => {
    const qs = opts?.bgExtend && opts.bgExtend > 0 ? `?bg_extend=${opts.bgExtend}` : ''
    return request<{ task_id: string; status: string }>(
      `/videos/${encodeURIComponent(name)}/run/${step}${qs}`,
      { method: 'POST' }
    )
  },
  resetStep: (name: string, step: string) =>
    request<{ deleted: string[] }>(`/videos/${encodeURIComponent(name)}/reset/${step}`, { method: 'POST' }),
  task: (id: string) => request<TaskSnapshot>(`/tasks/${id}`),
  allTasks: () => request<TaskSnapshot[]>('/tasks'),
  cancelTask: (id: string) =>
    request<{ task_id: string; signalled: boolean }>(`/tasks/${id}/cancel`, { method: 'POST' }),

  calibrateReady: () => request<{ ready: boolean }>('/calibrate/ready'),
  calibration: (name: string) => request<Record<string, unknown>>(`/videos/${encodeURIComponent(name)}/calibration`),

  calibrateDetect: (name: string) =>
    request<{ frame_w: number; frame_h: number; regions: Record<string, { x: number; y: number; w: number; h: number }> }>(
      `/videos/${encodeURIComponent(name)}/calibrate-detect`
    ),
  calibrateConfirm: (name: string, local_chat: Region, server_log: Region) =>
    request<{ task_id: string; status: string }>(
      `/videos/${encodeURIComponent(name)}/calibrate-confirm`,
      json('POST', { local_chat, server_log })
    ),

  entityMap: (name: string) => request<Record<string, string>>(`/videos/${encodeURIComponent(name)}/entity-map`),
  putEntityMap: (name: string, body: { you?: string; entities?: Record<string, string>; corrected?: Record<string, string> }) =>
    request<Record<string, string>>(`/videos/${encodeURIComponent(name)}/entity-map`, json('PUT', body)),

  modifiers: (name: string) => request<Record<string, unknown>>(`/videos/${encodeURIComponent(name)}/modifiers`),
  putModifiers: (name: string, body: Record<string, unknown>) =>
    request<Record<string, unknown>>(`/videos/${encodeURIComponent(name)}/modifiers`, json('PUT', body)),

  summons: (name: string) => request<string[]>(`/videos/${encodeURIComponent(name)}/summons`),
  putSummons: (name: string, summons: string[]) =>
    request<string[]>(`/videos/${encodeURIComponent(name)}/summons`, json('PUT', { summons })),
  deleteSummons: (name: string) =>
    request<{ cleared: boolean }>(`/videos/${encodeURIComponent(name)}/summons`, { method: 'DELETE' }),

  build: (name: string) => request<BuildConfig>(`/videos/${encodeURIComponent(name)}/build`),
  putBuild: (name: string, body: BuildConfig) =>
    request<BuildConfig>(`/videos/${encodeURIComponent(name)}/build`, json('PUT', body)),

  proficiency: (name: string) =>
    request<ProficiencyDetection>(`/videos/${encodeURIComponent(name)}/proficiency`),

  wordGlyphsCandidates: (name: string) =>
    request<{ phrase: string; image_url: string }[]>(
      `/videos/${encodeURIComponent(name)}/word-glyphs-candidates`
    ),
  wordGlyphsConfirm: (name: string, approved: string[]) =>
    request<{ saved: number }>(
      `/videos/${encodeURIComponent(name)}/word-glyphs-confirm`,
      json('POST', { approved })
    ),

  ocrSample: (name: string) =>
    request<OcrSampleFrame[]>(`/videos/${encodeURIComponent(name)}/ocr-sample`),

  learnFromSample: (name: string) =>
    request<{ task_id: string; status: string }>(
      `/videos/${encodeURIComponent(name)}/learn-from-sample`,
      { method: 'POST' }
    ),

  ocrGlyphMatches: (name: string) =>
    request<GlyphMatchesResult>(`/videos/${encodeURIComponent(name)}/ocr-glyph-matches`),

  putGlyphBlacklist: (name: string, blacklisted: string[]) =>
    request<{ blacklisted: string[] }>(
      `/videos/${encodeURIComponent(name)}/ocr-glyph-blacklist`,
      json('PUT', { blacklisted })
    ),

  weapons: () => request<WeaponEntry[]>('/weapons'),

  bazaar: () => request<BazaarItem[]>('/bazaar'),

  creatures: (q: string) =>
    request<CreatureModifiers[]>(`/creatures?q=${encodeURIComponent(q)}`),
  resolveCreatures: (names: string[]) =>
    request<CreatureModifiers[]>('/creatures/resolve', json('POST', { names })),

  huntingPlaces: () => request<HuntingPlace[]>('/hunting-places'),

  huntPresets: () => request<HuntPreset[]>('/hunt-presets'),
  saveHuntPreset: (preset: HuntPreset) =>
    request<HuntPreset[]>('/hunt-presets', json('PUT', preset)),
  deleteHuntPreset: (name: string) =>
    request<HuntPreset[]>(`/hunt-presets/${encodeURIComponent(name)}`, { method: 'DELETE' }),
}
