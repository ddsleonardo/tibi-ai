// Chart theme for the battle report — a single dark palette matching the webui.
//
// Categorical hues are assigned in FIXED order (never cycled): the Nth box/area
// trace always gets COLORWAY[N]. Semantic (type) colours encode identity of a
// damage source and are keyed by name, not rank.

// Fixed categorical order — vivid on the dark slate surface.
export const COLORWAY = [
  '#3b82f6', '#22c55e', '#f59e0b', '#ec4899', '#8b5cf6',
  '#14b8a6', '#f97316', '#38bdf8', '#a3e635', '#e11d48',
]

// Semantic source/type accents (identity, not rank).
export const TYPE_COLORS: Record<string, string> = {
  spell: '#3b82f6',
  rune: '#f97316',
  unknown: '#64748b',
  creature: '#22c55e',
  charm: '#8b5cf6',
}

export const TYPE_LABEL: Record<string, string> = {
  spell: 'Spell', rune: 'Rune', unknown: 'Unknown', creature: 'Creature', charm: 'Charm',
}

export interface BarRow {
  label: string
  type: string          // spell | rune | unknown | creature | charm
  frac: number          // 0..1 fill relative to the widest row
  valMain: string
  valSub?: string
  tip?: string          // HTML tooltip
  color?: string        // explicit fill (overrides `type`), e.g. per-player categorical
}

const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'
const INK_SOFT = '#94a3b8'

export function baseLayout(height: number, overrides: Record<string, any> = {}): Record<string, any> {
  return {
    showlegend: false,
    colorway: COLORWAY,
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { color: INK_SOFT, family: MONO, size: 11 },
    margin: { l: 54, r: 14, t: 10, b: 110 },
    height,
    hoverlabel: { font_family: MONO, font_size: 12, bgcolor: '#1e293b', bordercolor: '#334155' },
    xaxis: {
      tickangle: -35, gridcolor: 'rgba(148,163,184,0.14)', zeroline: false,
      linecolor: 'rgba(148,163,184,0.30)',
    },
    yaxis: {
      gridcolor: 'rgba(148,163,184,0.14)', zeroline: false,
      linecolor: 'rgba(148,163,184,0.30)',
    },
    ...overrides,
  }
}

// ── Trace builders ─────────────────────────────────────────────────────────

interface DistSeries { label: string; values: number[]; meta?: (string | number)[][] }
interface DistData { yaxis?: string; xaxis?: string; kind?: string; meta_keys?: string[]; series: DistSeries[] }

function boxHover(dist: DistData): string {
  const y = dist.yaxis ?? 'Value'
  let t = `${y}: <b>%{y:.0f}</b>`
  ;(dist.meta_keys ?? []).forEach((k, i) => { t += `<br>${k}: %{customdata[${i}]}` })
  return t + '<extra></extra>'
}

export function boxTraces(dist: DistData): any[] {
  const ht = boxHover(dist)
  return dist.series.map((s) => ({
    type: 'box', y: s.values, name: s.label,
    boxpoints: 'all', jitter: 0.5, pointpos: 0, width: 0.5,
    customdata: s.meta, hovertemplate: ht,
    marker: { size: 3, opacity: 0.4 }, line: { width: 1.3 },
  }))
}

export function histTraces(dist: DistData): { traces: any[]; maxT: number } {
  let maxT = 1
  for (const s of dist.series) for (const v of s.values) if (v > maxT) maxT = v
  const traces = dist.series.map((s) => ({
    type: 'histogram', x: s.values, name: s.label, opacity: 0.75,
    histnorm: 'percent', xbins: { start: 0.5, end: maxT + 0.5, size: 1 },
  }))
  return { traces, maxT }
}

// Single-series bar chart: one bar per spell, coloured in the same fixed
// COLORWAY order the histogram legend uses so the two plots read as one.
export function barTraces(dist: DistData): any[] {
  const x = dist.series.map((s) => s.label)
  const y = dist.series.map((s) => s.values[0] ?? 0)
  const colors = dist.series.map((_, i) => COLORWAY[i % COLORWAY.length])
  const meta = dist.series.map((s) => s.meta?.[0] ?? [])
  const key = dist.meta_keys?.[0] ?? 'Casts'
  return [{
    type: 'bar', x, y, marker: { color: colors },
    text: y.map((v) => v.toFixed(1)), textposition: 'outside', cliponaxis: false,
    customdata: meta,
    hovertemplate: `%{x}<br>${dist.yaxis ?? 'Avg'}: <b>%{y:.2f}</b><br>${key}: %{customdata[0]}<extra></extra>`,
  }]
}

interface Timeline { frames: number[]; labels: string[]; series: { player: string; values: number[] }[] }

export function areaTraces(tl: Timeline): any[] {
  return tl.series.map((s) => ({
    type: 'scatter', mode: 'lines', name: s.player,
    x: tl.frames, y: s.values, text: tl.labels,
    stackgroup: 'one', line: { width: 1.4 },
    hovertemplate: '%{fullData.name}: <b>%{y:,}</b><br>%{text}<extra></extra>',
  }))
}
