export interface VideoRecord {
  name: string
  dungeon: string
  party: string
  level: number | null
  tags: string[]
  notes: string
  status: Record<string, string>
  media: VideoMedia
}

/** Read from the file itself; null where it could not be opened. */
export interface VideoMedia {
  size_bytes: number
  duration_s: number | null
  width: number | null
  height: number | null
}

export interface HuntTotal { name: string; damage: number; kills: number }

export interface HitStats { hits: number; avg: number; max: number }

/** Damage one player took. `grouped` adds up a creature's hits landing at once. */
export interface DamageTakenData {
  ready: boolean
  reason?: string
  duration_s?: number | null
  rows: { creature: string | null; total: number; split: HitStats; grouped: HitStats }[]
}

/** Times are seconds into the video. `idle` is every long stretch without a kill. */
export interface KillTimelineData {
  fps: number | null
  duration_s: number | null
  kills: { t: number; creature: string }[]
  idle: { start: number; end: number }[]
}

/** Headline numbers of one analysed hunt. Lists are by damage, most first. */
export interface HuntSummary {
  t_start: string | null
  t_end: string | null
  duration_s: number | null
  damage: number
  kills: number
  players: HuntTotal[]
  creatures: HuntTotal[]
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
  /** Null until the step prints a progress bar; most never do. */
  progress: { percent: number; eta_s: number } | null
  log: string[]
}

export interface Region {
  x: number
  y: number
  w: number
  h: number
}

/** A piece of a line, placed in the frame image's pixels. */
export interface OcrSegment {
  x_start: number
  x_end: number
  text: string
  glyph: 'word' | 'char'
  /** Each matched glyph: [x_start, x_end, text]. A word glyph is a single one. */
  chars?: [number, number, string][]
  /** What character glyphs alone read here, when that is not what the word glyph says. */
  letters?: string
  /** [x_start, x_end, text] of the word there, going by the letters. */
  whole_word?: [number, number, string] | null
}

export interface OcrSampleLine {
  text: string
  has_timestamp: boolean
  is_continuation: boolean
  /** Missing, like segments, from samples taken before 2026-12-26. */
  y?: number
  segments?: OcrSegment[]
}

export type SkipKind = 'lost' | 'repeated' | 'covered' | 'cleared' | 'unknown'

export interface SkipFrame {
  frame: number
  timestamp: string
  /** Which of the region's lines hold text, by index into line_ys. */
  lines: number[]
  image_url: string
}

/** A frame that shares no lines with the one before, as far as cropping could tell. */
export interface FrameSkip {
  kind: SkipKind
  before: SkipFrame
  after: SkipFrame
  /** Lines of `after` that were in `before` all along. */
  repeated: number[]
  /** How many lines below those are new; null when nothing matched. */
  new: number | null
}

export interface SkipRegion {
  region: string
  frames: number
  line_ys: number[]
  width: number
  height: number
  skips: FrameSkip[]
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
  perks?:        string[]        // "T{tier}:{text}" — ready for build.perks
  weapon_ratio?: number
  event_count?:  number
  raw?:          { weapon: string; perks: { column: number; text: string }[] }
  matches?:      { column: number; text: string; swapped: boolean; ocr: string }[]
}

export interface WornItem {
  item:        string | null     // null when it could not be told apart
  id?:         number            // the client's item id
  image?:      string            // data URI off the video, when item is null
  imbuements?: { name: string | null; image: string }[]
}

export interface EquipmentData {
  found:      boolean
  read_at_s?: number
  slots:      Record<string, WornItem>
}

export interface ProficiencyPerk {
  text:      string
  img:       string
  small_img: string
  title:     string
  swapped?:  boolean         // not on the weapon's own list; see withPerks()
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

export interface WebUiInputNeeded {
  WEBUI_INPUT_NEEDED: 'player_pick' | 'entity_classify' | 'summons'
  candidates?: [string, number][]          // player_pick
  unclassified?: { name: string; count: number }[]  // entity_classify
  creatures?: string[]                     // summons
}

// ── Battle report ────────────────────────────────────────────────────────

export interface ReportPlayer {
  name: string
  instances: number
  damage: number
  kills: number
  per_min: number | null
  relevant: boolean
}

export interface ReportMeta {
  stem: string
  title: string
  t_start: string
  t_end: string
  duration_s: number | null
  fmin: number
  fmax: number
  n_players: number
  players: ReportPlayer[]
  min_instances_per_minute: number
}

export interface BattleReportData {
  ready: boolean
  reason?: string
  meta: ReportMeta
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
  /** The log window overflowed on this frame — lines may have been lost. */
  skip: boolean
}

/** One hit a creature landed on a player. */
export interface TakenInstance {
  frame: number
  game_time: string | null
  /** Null when the log names no attacker. */
  creature: string | null
  player: string
  amount: number
  /** Hits sharing a moment follow each other in the log with nothing between. */
  moment: number
}

export interface TakenInstancesData {
  ready: boolean
  reason?: string
  rows: TakenInstance[]
  count?: number
}

export interface SpellUsageRow {
  source: string
  words: string | null
  casts: number
  hits: number
  damage: number
}

export interface SpellUsageTotals {
  casts: number
  hits: number
  damage: number
}

export interface SpellUsageData {
  ready: boolean
  reason?: string
  player: string | null
  rows: SpellUsageRow[]
  unknown: SpellUsageTotals
  reflection: SpellUsageTotals
  totals: SpellUsageTotals
}

export interface CastGap {
  v: number            // seconds since the previous cast of the same spell
  f: number            // frame of the later cast
}

export interface CastIntervalRow {
  source: string
  words: string | null  // null for runes, which have no incantation
  n: number             // gaps plotted
  over: number          // gaps left out for exceeding max_gap
  mean: number
  median: number
  box: SpreadBox | null
  points: CastGap[]
}

export interface CastIntervalData {
  ready: boolean
  reason?: string
  player: string | null
  max_gap: number
  rows: CastIntervalRow[]
}

export interface CharmUsageRow {
  charm: string
  label: string
  kind: 'proc' | 'crit'
  creature: string
  triggers: number
  hits: number
  opportunities: number
  rate: number | null
  damage: number
  expected: number[] | null
}

export interface CharmUsageData {
  ready: boolean
  reason?: string
  player: string | null
  rows: CharmUsageRow[]
  totals: { triggers: number; damage: number }
}

/** The charms one character has unlocked, by lowercase name, with their tier. */
export interface CharmSettings {
  tiers: Record<string, number>
  level: number | null
  max_hp: number | null
  max_mana: number | null
}

export interface CharmPlanRow {
  charm: string
  kind: 'major' | 'minor'
  tier: number
  unit: string
  creature: string | null            // null when no creature is left for it
  value: number | null               // expected gain there per `per_kills` kills of the mix
  values: Record<string, number>     // expected gain on every creature
}

export interface CharmPlanData {
  per_kills: number
  damage: number                     // what the character deals in that many kills
  creatures: { name: string; recordings: number }[]   // 0 recordings: sized by its HP
  unknown: string[]                  // no recording and no HP to go by
  rows: CharmPlanRow[]
}

/** Crit ratio for one creature. A crit is rolled per attack, so the rolls are
 *  the attacks that landed on the creature — once each, however many of it the
 *  attack hit — not the individual damage instances. */
export interface CritCreatureRow {
  name: string
  attacks: number        // the rolls
  hits: number           // damage instances behind them, for context
  crits: number
  low_crits: number      // of `crits`, the ones Low Blow tagged
  rate: number | null
  enough: boolean        // attacks >= min_creature_attacks
}

/** Crit ratio for one spell — one roll per cast. */
export interface CritSpellRow {
  source: string
  words: string | null   // the incantation, null for runes
  casts: number
  hits: number
  crits: number
  low_only: number       // of `crits`, casts whose only crits were Low Blow's
  rate: number | null
  enough: boolean        // casts >= min_spell_casts
}

export interface CritRatesData {
  ready: boolean
  reason?: string
  player: string | null
  creatures: CritCreatureRow[]
  spells: CritSpellRow[]
  /** Pooled rate per chart: `attack_*` counts (attack, creature) rolls, the
   *  creature chart's unit; `cast_*` counts casts, the spell chart's. */
  overall: {
    attacks: number; attack_crits: number; attack_rate: number | null
    casts: number; cast_crits: number; cast_rate: number | null
  }
  min_creature_attacks: number
  min_spell_casts: number
}

/** One damage instance (or one cast, in the events view) on the spread chart.
 *  Keys are short because a busy hunt ships thousands of these. */
export interface SpreadPoint {
  v: number            // damage
  c: boolean           // critical
  l: boolean           // Low Blow charm (always a subset of `c`)
  s: boolean           // Savage Blow charm (a subset of `c`, never with `l`)
  f: number            // video frame
  n: string | null     // creature, or null when a cast spanned several
  h?: number           // hits in the cast (events view only)
}

export interface SpreadBox {
  q1: number; med: number; q3: number; lo: number; hi: number
}

export interface SpreadRow {
  source: string
  words: string | null    // the incantation, null for runes
  n: number
  crits: number
  lows: number
  savages: number
  median: number
  box: SpreadBox | null   // null when there are too few points to summarise
  points: SpreadPoint[]
}

export interface DamageSpreadData {
  ready: boolean
  reason?: string
  player: string | null
  hits: SpreadRow[]
  events: SpreadRow[]
}

/** One event on a per-creature summary box plot: a self-heal, a mana drain. */
export interface CreatureBoxPoint {
  v: number            // hitpoints healed / mana drained
  f: number            // video frame
  t: string | null     // game time
}

export interface CreatureBoxRow {
  creature: string
  /** Set when the chart splits a creature per player (mana drain); the pair is
   *  the box, and the player is what the colour says. */
  player?: string | null
  n: number
  total: number           // what this creature added up to over the hunt
  median: number
  box: SpreadBox | null   // null when there are too few events to summarise
  points: CreatureBoxPoint[]
}

export interface LootItem {
  item: string
  is_coin: boolean
  stackable: boolean
  drops: number
  drop_rate: number
  total: number
  avg_per_drop: number
  avg_per_kill: number
  /** Stackables only — a non-stackable always drops singly. */
  min: number | null
  max: number | null
  /** What an NPC pays, per unit. Null when neither the wiki nor the user has one. */
  npcvalue: number | null
  /** True when npcvalue is a price the user typed in, not the wiki's. */
  custom_value: boolean
  value_total: number
}

export interface LootCreature {
  creature: string
  kills: number
  items: LootItem[]
  value_total: number
  value_per_kill: number
  /** Distinct items with no npcvalue, so they counted as zero. */
  unpriced: number
}

export interface LootSummaryData {
  ready: boolean
  reason?: string
  rows: LootCreature[]
  kills?: number
}

export interface CreatureBoxData {
  ready: boolean
  reason?: string
  rows: CreatureBoxRow[]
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

export interface GameWindows {
  windows: { title: string; x: number; y: number; w: number; h: number }[]
  warnings: string[]
}

export const api = {
  videos: () => request<VideoRecord[]>('/videos'),
  video: (name: string) => request<VideoRecord>(`/videos/${encodeURIComponent(name)}`),
  /** Keyed by filename without its extension; only analysed hunts are in it. */
  summaries: () => request<Record<string, HuntSummary>>('/summaries'),
  thumbnailUrl: (name: string, view: 'full' | 'game') =>
    `${base}/videos/${encodeURIComponent(name)}/thumbnail?view=${view}`,
  steps: () => request<string[]>('/steps'),
  report: (name: string) =>
    request<BattleReportData>(`/videos/${encodeURIComponent(name)}/report`),
  instances: (name: string) =>
    request<InstancesData>(`/videos/${encodeURIComponent(name)}/instances`),
  spellUsage: (name: string, player?: string) =>
    request<SpellUsageData>(`/videos/${encodeURIComponent(name)}/spell-usage`
      + (player ? `?player=${encodeURIComponent(player)}` : '')),
  castIntervals: (name: string, player?: string) =>
    request<CastIntervalData>(`/videos/${encodeURIComponent(name)}/cast-intervals`
      + (player ? `?player=${encodeURIComponent(player)}` : '')),
  charmUsage: (name: string, player?: string) =>
    request<CharmUsageData>(`/videos/${encodeURIComponent(name)}/charm-usage`
      + (player ? `?player=${encodeURIComponent(player)}` : '')),
  charms: (player: string) => request<CharmSettings>(`/charms/${encodeURIComponent(player)}`),
  putCharms: (player: string, body: CharmSettings) =>
    request<CharmSettings>(`/charms/${encodeURIComponent(player)}`, json('PUT', body)),
  charmCharacters: () => request<string[]>('/charms'),
  charmPlan: (player: string, creatures: HuntPresetCreature[]) =>
    request<CharmPlanData>('/charm-plan', json('POST', { player, creatures })),
  critRates: (name: string, player?: string) =>
    request<CritRatesData>(`/videos/${encodeURIComponent(name)}/crit-rates`
      + (player ? `?player=${encodeURIComponent(player)}` : '')),
  damageSpread: (name: string, player?: string) =>
    request<DamageSpreadData>(`/videos/${encodeURIComponent(name)}/damage-spread`
      + (player ? `?player=${encodeURIComponent(player)}` : '')),
  creatureHealing: (name: string) =>
    request<CreatureBoxData>(`/videos/${encodeURIComponent(name)}/creature-healing`),
  lootSummary: (name: string) =>
    request<LootSummaryData>(`/videos/${encodeURIComponent(name)}/loot-summary`),
  itemValues: () => request<Record<string, number>>('/item-values'),
  /** Set one item's NPC unit price, or clear the override with null. */
  setItemValue: (item: string, value: number | null) =>
    request<Record<string, number>>('/item-values', json('PUT', { item, value })),
  manaDrain: (name: string) =>
    request<CreatureBoxData>(`/videos/${encodeURIComponent(name)}/mana-drain`),
  damageTaken: (name: string, player: string) =>
    request<DamageTakenData>(`/videos/${encodeURIComponent(name)}/damage-taken?player=${encodeURIComponent(player)}`),
  takenInstances: (name: string) =>
    request<TakenInstancesData>(`/videos/${encodeURIComponent(name)}/taken-instances`),
  killTimeline: (name: string) =>
    request<KillTimelineData>(`/videos/${encodeURIComponent(name)}/kill-timeline`),
  frameUrl: (name: string, frame: number, w?: number) =>
    `${base}/videos/${encodeURIComponent(name)}/frame/${frame}${w ? `?w=${w}` : ''}`,
  updateTags: (name: string, patch: Partial<Pick<VideoRecord, 'dungeon' | 'party' | 'level' | 'tags' | 'notes'>>) =>
    request<VideoRecord>(`/videos/${encodeURIComponent(name)}/tags`, json('PUT', patch)),
  runStep: (name: string, step: string, opts?: { bgExtend?: number; randomFrames?: boolean }) => {
    const qs = opts?.randomFrames ? '?random_frames=true'
      : opts?.bgExtend && opts.bgExtend > 0 ? `?bg_extend=${opts.bgExtend}` : ''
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
  windows: (name: string) => request<GameWindows>(`/videos/${encodeURIComponent(name)}/windows`),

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

  summons: (name: string) => request<string[]>(`/videos/${encodeURIComponent(name)}/summons`),
  putSummons: (name: string, summons: string[]) =>
    request<string[]>(`/videos/${encodeURIComponent(name)}/summons`, json('PUT', { summons })),
  deleteSummons: (name: string) =>
    request<{ cleared: boolean }>(`/videos/${encodeURIComponent(name)}/summons`, { method: 'DELETE' }),

  build: (name: string) => request<BuildConfig>(`/videos/${encodeURIComponent(name)}/build`),
  putBuild: (name: string, body: BuildConfig) =>
    request<BuildConfig>(`/videos/${encodeURIComponent(name)}/build`, json('PUT', body)),

  equipment: (name: string) =>
    request<EquipmentData>(`/videos/${encodeURIComponent(name)}/equipment`),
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

  frameSkips: (name: string) => request<SkipRegion[]>(`/videos/${encodeURIComponent(name)}/frame-skips`),

  ocrSample: (name: string) =>
    request<OcrSampleFrame[]>(`/videos/${encodeURIComponent(name)}/ocr-sample`),

  rereadOcrSample: (name: string) =>
    request<OcrSampleFrame[]>(`/videos/${encodeURIComponent(name)}/ocr-sample/reread`, { method: 'POST' }),

  createWordGlyph: (name: string, glyph: { phrase: string; frame_no: number; y: number; x_start: number; x_end: number }) =>
    request<{ phrase: string }>(`/videos/${encodeURIComponent(name)}/word-glyphs`, json('POST', glyph)),

  ocrGlyphMatches: (name: string) =>
    request<GlyphMatchesResult>(`/videos/${encodeURIComponent(name)}/ocr-glyph-matches`),

  putGlyphBlacklist: (name: string, blacklisted: string[]) =>
    request<{ blacklisted: string[] }>(
      `/videos/${encodeURIComponent(name)}/ocr-glyph-blacklist`,
      json('PUT', { blacklisted })
    ),

  weapons: () => request<WeaponEntry[]>('/weapons'),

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
