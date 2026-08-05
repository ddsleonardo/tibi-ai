/**
 * Shared geometry for the report's box-plot charts (damage spread, creature
 * healing): where each category's box and dots land in the SVG, and which dot
 * the pointer is over.
 *
 * Callers keep their own row and point types — this module asks for accessors
 * instead — and own all of the markup. Nothing here knows what a crit or a heal
 * is; it only knows categories, values and draw layers.
 */

export interface BoxSummary { q1: number; med: number; q3: number; lo: number; hi: number }

export interface Pad { l: number; r: number; t: number; b: number }
export const PAD: Pad = { l: 60, r: 14, t: 12, b: 30 }

const CHAR_W = 6.6      // ~11px sans, close enough to lay out
const BOX_MAX = 44      // widest a box gets, however few categories there are
const GAP = 1.5         // clearance either side of the axis, for two-sided spreads

export interface Placed<P> { x: number; y: number; p: P }
export type Layers<P> = Record<string, Placed<P>[]>

export interface Cat<R, P> {
  row: R
  cx: number
  half: number                  // half the box width
  box: BoxSummary | null        // in SVG px (so q1 sits *below* q3)
  layers: Layers<P>
}

export interface Plot<R, P> {
  cats: Cat<R, P>[]
  ticks: number[]
  ymax: number
  w: number; plotW: number; plotH: number; pad: Pad
  stagger: boolean              // labels on two rows, see layout()
  maxChars: number              // how much label fits in a band
  y: (v: number) => number
}

export interface LayoutSpec<R, P> {
  height: number
  label: (r: R) => string
  box: (r: R) => BoxSummary | null
  points: (r: R) => P[]
  value: (p: P) => number
  /** Draw order, and the keys of `cat.layers`. Default: a single `all` layer. */
  layerKeys?: string[]
  layer?: (p: P) => string
  /** Which side of the category axis a point spreads to. Omit to spread both
   *  ways, which is what a single population wants. */
  side?: (p: P) => 1 | -1
  pad?: Partial<Pad>
}

/** Spread the dots of one category so a stack of equal values stays readable.
 *  Deterministic (0…1), so the picture doesn't reshuffle on every re-render. */
export const jitter = (i: number) => ((i * 2654435761) % 1024) / 1024

export function niceTicks(max: number): number[] {
  if (max <= 0) return [0]
  const raw = max / 4
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? mag * 10
  const out: number[] = []
  for (let v = 0; v <= max; v += step) out.push(v)
  return out
}

export const clip = (s: string, max: number) =>
  (s.length > max ? `${s.slice(0, max - 1)}…` : s)

export function layout<R, P>(rows: R[], w: number, spec: LayoutSpec<R, P>): Plot<R, P> {
  const pad = { ...PAD, ...spec.pad }
  const keys = spec.layerKeys ?? ['all']
  const plotW = Math.max(120, w - pad.l - pad.r)
  const band = rows.length ? plotW / rows.length : plotW
  // Category names are long ("Executioner's Throw", "Hand of Cursed Fate"). When
  // one doesn't fit flat in its band the labels go on two alternating rows,
  // which buys each of them a neighbour's width — cheaper to read than tilted
  // text, and it can't run off the left edge the way a rotated label does.
  const longest = Math.max(0, ...rows.map((r) => spec.label(r).length))
  const stagger = longest * CHAR_W > band - 8
  const padB = pad.b + (stagger ? 30 : 16)
  const plotH = Math.max(80, spec.height - pad.t - padB)
  const ymax = Math.max(1, ...rows.flatMap((r) => spec.points(r).map(spec.value))) * 1.04
  const y = (v: number) => pad.t + plotH * (1 - v / ymax)

  const cats: Cat<R, P>[] = rows.map((row, i) => {
    const cx = pad.l + band * (i + 0.5)
    const half = Math.min(BOX_MAX, band * 0.42) / 2
    const spread = Math.min(band * 0.62, half * 3.2)
    const b = spec.box(row)
    const layers: Layers<P> = {}
    for (const k of keys) layers[k] = []

    spec.points(row).forEach((p, k) => {
      const j = jitter(k + i * 7919)
      const off = spec.side
        ? (GAP + j * (spread / 2 - GAP)) * spec.side(p)
        : (j * 2 - 1) * (spread / 2)
      layers[spec.layer ? spec.layer(p) : keys[0]].push(
        { x: cx + off, y: y(spec.value(p)), p })
    })

    return {
      row, cx, half,
      box: b && { q1: y(b.q1), med: y(b.med), q3: y(b.q3), lo: y(b.lo), hi: y(b.hi) },
      layers,
    }
  })

  return {
    cats, ymax, w, plotW, plotH, stagger, y,
    pad: { ...pad, b: padB },
    maxChars: Math.max(4, Math.floor(((stagger ? band * 2 : band) - 10) / CHAR_W)),
    ticks: niceTicks(ymax),
  }
}

/** The category under the pointer, plus its nearest dot within ``radius``. */
export function pick<R, P>(plot: Plot<R, P>, e: MouseEvent, radius = 20):
    { cat: Cat<R, P>; pt: Placed<P> | null } | null {
  const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect()
  // The SVG scales to the card, so client pixels have to come back to viewBox
  // units before they can be compared with the laid-out points.
  const k = plot.w / rect.width
  const mx = (e.clientX - rect.left) * k
  const my = (e.clientY - rect.top) * k
  const band = plot.cats.length ? plot.plotW / plot.cats.length : plot.plotW
  const cat = plot.cats[Math.floor((mx - plot.pad.l) / band)]
  if (!cat) return null

  let best: Placed<P> | null = null
  let bestD = radius * k
  for (const layer of Object.values(cat.layers)) {
    for (const pl of layer) {
      const d = Math.hypot(pl.x - mx, pl.y - my)
      if (d < bestD) { bestD = d; best = pl }
    }
  }
  return { cat, pt: best }
}
