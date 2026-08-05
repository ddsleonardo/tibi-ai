<script lang="ts">
  import { api, type DamageSpreadData, type SpreadRow, type SpreadPoint } from './api'

  export let name: string
  export let player: string | null = null

  let data: DamageSpreadData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''
  let asTable = false

  async function load(video: string, who: string | null) {
    loading = true
    error = ''
    try {
      const r = await api.damageSpread(video, who ?? undefined)
      data = r
      if (!r.ready) error = r.reason ?? 'No damage data.'
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    } finally {
      loading = false
    }
  }

  // Refetch whenever the video or the player tab changes.
  $: {
    const key = `${name}|${player ?? ''}`
    if (key !== loadedKey) {
      loadedKey = key
      load(name, player)
    }
  }

  $: hitRows = data?.hits ?? []
  $: eventRows = data?.events ?? []
  $: hasRows = hitRows.length > 0 || eventRows.length > 0

  // ── Layout ──────────────────────────────────────────────────────────────────
  const PAD = { l: 60, r: 14, t: 12, b: 30 }
  const H = 340
  const CHAR_W = 6.6                       // ~11px sans, close enough to lay out
  const BOX_MAX = 44
  const GAP = 1.5                          // clearance either side of the axis
  let width = 760                          // bound to the card, so the SVG reflows

  type Placed = { x: number; y: number; p: SpreadPoint }
  type Cat = {
    row: SpreadRow
    cx: number
    half: number                           // half the box width
    box: { q1: number; med: number; q3: number; lo: number; hi: number } | null
    plain: Placed[]; crit: Placed[]; low: Placed[]
  }
  type Plot = {
    cats: Cat[]; ticks: number[]; ymax: number
    w: number; plotW: number; plotH: number; padB: number
    stagger: boolean                       // labels on two rows, see layout()
    maxChars: number
  }

  /** Spread the dots of one category so a stack of equal values stays readable.
   *  Deterministic (0…1), so the picture doesn't reshuffle on every re-render. */
  const jitter = (i: number) => ((i * 2654435761) % 1024) / 1024

  function niceTicks(max: number): number[] {
    if (max <= 0) return [0]
    const raw = max / 4
    const mag = Math.pow(10, Math.floor(Math.log10(raw)))
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? mag * 10
    const out: number[] = []
    for (let v = 0; v <= max; v += step) out.push(v)
    return out
  }

  /** ``splitLow`` keeps Low Blow in its own layer; without it those points are
   *  simply crits, which is what they are on the per-hit chart. */
  function layout(rows: SpreadRow[], w: number, splitLow: boolean): Plot {
    const plotW = Math.max(120, w - PAD.l - PAD.r)
    const band = rows.length ? plotW / rows.length : plotW
    // Spell names are long ("Executioner's Throw"). When one doesn't fit flat in
    // its band the labels go on two alternating rows, which buys each of them a
    // neighbour's width — cheaper to read than tilted text, and it can't run off
    // the left edge the way a rotated label does.
    const longest = Math.max(0, ...rows.map((r) => r.source.length))
    const stagger = longest * CHAR_W > band - 8
    const padB = PAD.b + (stagger ? 30 : 16)
    const plotH = Math.max(80, H - PAD.t - padB)
    const ymax = Math.max(1, ...rows.flatMap((r) => r.points.map((p) => p.v))) * 1.04
    const y = (v: number) => PAD.t + plotH * (1 - v / ymax)

    const cats = rows.map((row, i) => {
      const cx = PAD.l + band * (i + 0.5)
      const half = Math.min(BOX_MAX, band * 0.42) / 2
      const spread = Math.min(band * 0.62, half * 3.2)
      const cat: Cat = {
        row, cx, half,
        box: row.box && {
          q1: y(row.box.q1), med: y(row.box.med), q3: y(row.box.q3),
          lo: y(row.box.lo), hi: y(row.box.hi),
        },
        plain: [], crit: [], low: [],
      }
      // Crits (Low Blow among them) sit in the right half of the band, plain
      // hits in the left, so the two populations can be compared as shapes
      // instead of being read out of one overlapping cloud.
      row.points.forEach((p, k) => {
        const off = (GAP + jitter(k + i * 7919) * (spread / 2 - GAP)) * (p.c || p.l ? 1 : -1)
        const placed = { x: cx + off, y: y(p.v), p }
        if (splitLow && p.l) cat.low.push(placed)
        else if (p.c) cat.crit.push(placed)
        else cat.plain.push(placed)
      })
      return cat
    })

    return {
      cats, ymax, w, plotW, plotH, padB, stagger,
      maxChars: Math.max(4, Math.floor(((stagger ? band * 2 : band) - 10) / CHAR_W)),
      ticks: niceTicks(ymax),
    }
  }

  // One dot per damage instance, then one dot per cast. Low Blow only gets its
  // own colour on the cast chart.
  $: views = [
    { kind: 'hit' as const,  label: 'Per hit',  rows: hitRows,   plot: layout(hitRows, width, false) },
    { kind: 'cast' as const, label: 'Per cast', rows: eventRows, plot: layout(eventRows, width, true) },
  ]

  // ── Hover ───────────────────────────────────────────────────────────────────
  type Hover = { cat: Cat; pt: Placed | null; kind: 'hit' | 'cast' }
  let hovered: Hover | null = null
  let tipX = 0
  let tipY = 0

  function onMove(e: MouseEvent, plot: Plot, kind: 'hit' | 'cast') {
    const box = (e.currentTarget as SVGSVGElement).getBoundingClientRect()
    // The SVG scales to the card, so client pixels have to come back to
    // viewBox units before they can be compared with the laid-out points.
    const k = plot.w / box.width
    const mx = (e.clientX - box.left) * k
    const my = (e.clientY - box.top) * k
    const band = plot.cats.length ? plot.plotW / plot.cats.length : plot.plotW
    const i = Math.floor((mx - PAD.l) / band)
    const cat = plot.cats[i]
    if (!cat) { hovered = null; return }

    let best: Placed | null = null
    let bestD = 20 * k
    for (const layer of [cat.low, cat.crit, cat.plain]) {
      for (const pl of layer) {
        const d = Math.hypot(pl.x - mx, pl.y - my)
        if (d < bestD) { bestD = d; best = pl }
      }
    }
    hovered = { cat, pt: best, kind }
    tipX = Math.min(e.clientX + 14, window.innerWidth - 250)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => Math.round(x).toLocaleString()
  const clip = (s: string, max: number) => (s.length > max ? `${s.slice(0, max - 1)}…` : s)
  const lo = (r: SpreadRow) => Math.min(...r.points.map((p) => p.v))
  const hi = (r: SpreadRow) => Math.max(...r.points.map((p) => p.v))
</script>

<div class="card spread-card">
  <div class="spread-head">
    <h2>Damage spread</h2>
    <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
      {asTable ? 'Chart' : 'Numbers'}
    </button>
  </div>

  {#if loading}
    <div class="state">Loading damage spread…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !hasRows}
    <div class="state">No attributed spell damage in this hunt.</div>
  {:else if asTable}
    {#each views as view (view.kind)}
      <h3 class="plot-title">{view.label}</h3>
      <div class="table-wrap">
        <table class="spread-table">
          <!-- Fixed widths, so the two tables line up column for column even
               though per-cast numbers are an order of magnitude longer. -->
          <colgroup>
            <col class="c-src" />
            <col class="c-n" />
            <col span="5" class="c-val" />
            <col span="2" class="c-n" />
          </colgroup>
          <thead>
            <tr>
              <th>source</th><th class="num">n</th><th class="num">min</th>
              <th class="num">q1</th><th class="num">median</th><th class="num">q3</th>
              <th class="num">max</th><th class="num">crits</th><th class="num">low blow</th>
            </tr>
          </thead>
          <tbody>
            {#each view.rows as r (r.source)}
              <tr>
                <td>{r.source}</td>
                <td class="num">{n(r.n)}</td>
                <td class="num">{n(lo(r))}</td>
                <td class="num">{r.box ? n(r.box.q1) : '—'}</td>
                <td class="num">{n(r.median)}</td>
                <td class="num">{r.box ? n(r.box.q3) : '—'}</td>
                <td class="num">{n(hi(r))}</td>
                <td class="num">{n(r.crits)}</td>
                <td class="num">{n(r.lows)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/each}
  {:else}
    <div class="plots" bind:clientWidth={width}>
    {#each views as view (view.kind)}
      <h3 class="plot-title">{view.label}</h3>
      <svg viewBox="0 0 {view.plot.w} {H}" width={view.plot.w} height={H} role="img"
           aria-label="{view.label} damage distribution per spell"
           on:mousemove={(e) => onMove(e, view.plot, view.kind)}
           on:mouseleave={() => (hovered = null)}>
        <!-- Grid + y axis -->
        {#each view.plot.ticks as t}
          {@const y = PAD.t + view.plot.plotH * (1 - t / view.plot.ymax)}
          <line class="grid" x1={PAD.l} x2={PAD.l + view.plot.plotW} y1={y} y2={y} />
          <text class="tick" x={PAD.l - 8} y={y + 3.5} text-anchor="end">{n(t)}</text>
        {/each}

        {#each view.plot.cats as cat (cat.row.source)}
          {@const on = hovered?.kind === view.kind && hovered.cat.row.source === cat.row.source}
          <g class="cat" class:on>
            {#if cat.box}
              <line class="whisker" x1={cat.cx} x2={cat.cx} y1={cat.box.hi} y2={cat.box.q3} />
              <line class="whisker" x1={cat.cx} x2={cat.cx} y1={cat.box.q1} y2={cat.box.lo} />
              <line class="whisker" x1={cat.cx - cat.half / 2} x2={cat.cx + cat.half / 2}
                    y1={cat.box.hi} y2={cat.box.hi} />
              <line class="whisker" x1={cat.cx - cat.half / 2} x2={cat.cx + cat.half / 2}
                    y1={cat.box.lo} y2={cat.box.lo} />
              <rect class="box-fill" x={cat.cx - cat.half} y={cat.box.q3}
                    width={cat.half * 2} height={Math.max(1, cat.box.q1 - cat.box.q3)} rx="2" />
            {/if}

            {#each cat.plain as pl}<circle class="dot" cx={pl.x} cy={pl.y} r="2.1" />{/each}
            {#each cat.crit as pl}<circle class="dot crit" cx={pl.x} cy={pl.y} r="2.5" />{/each}
            <!-- Low Blow is a diamond as well as orange: red/orange is the one
                 pair colour-blind readers can't split. -->
            {#each cat.low as pl}
              <rect class="dot low" x={pl.x - 2.7} y={pl.y - 2.7} width="5.4" height="5.4"
                    transform="rotate(45 {pl.x} {pl.y})" />
            {/each}

            <!-- Outline and median ride above the dots — under a thousand of
                 them the summary would be buried. -->
            {#if cat.box}
              <rect class="box-line" x={cat.cx - cat.half} y={cat.box.q3}
                    width={cat.half * 2} height={Math.max(1, cat.box.q1 - cat.box.q3)} rx="2" />
              <line class="median" x1={cat.cx - cat.half} x2={cat.cx + cat.half}
                    y1={cat.box.med} y2={cat.box.med} />
            {/if}
          </g>
        {/each}

        <!-- x labels -->
        {#each view.plot.cats as cat, i (cat.row.source)}
          {@const on = hovered?.kind === view.kind && hovered.cat.row.source === cat.row.source}
          {@const ly = PAD.t + view.plot.plotH + 16 + (view.plot.stagger && i % 2 ? 15 : 0)}
          <text class="xlab" class:on x={cat.cx} y={ly} text-anchor="middle"
          >{clip(cat.row.source, view.plot.maxChars)}</text>
        {/each}

        {#if hovered && hovered.kind === view.kind && hovered.pt}
          <circle class="halo" cx={hovered.pt.x} cy={hovered.pt.y} r="5.5" />
        {/if}
      </svg>

      <div class="legend">
        <span class="key k-plain">Normal</span>
        <span class="key k-crit">Crit</span>
        {#if view.kind === 'cast'}<span class="key k-low">Low Blow</span>{/if}
      </div>
    {/each}
    </div>
  {/if}
</div>

{#if hovered && !asTable}
  <div class="tip" style="left:{tipX}px; top:{tipY}px">
    <strong>{hovered.cat.row.source}</strong>
    {#if hovered.cat.row.words}
      <span class="tip-words">{hovered.cat.row.words}</span>
    {/if}
    <dl>
      <dt>{hovered.kind === 'hit' ? 'Hits' : 'Casts'}</dt>
      <dd>{n(hovered.cat.row.n)}</dd>
      <dt>Median</dt><dd>{n(hovered.cat.row.median)}</dd>
      {#if hovered.cat.row.box}
        <dt>Q1 – Q3</dt>
        <dd>{n(hovered.cat.row.box.q1)} – {n(hovered.cat.row.box.q3)}</dd>
      {/if}
      {#if hovered.pt}
        <dt>{hovered.kind === 'hit' ? 'Hit' : 'Cast'}</dt>
        <dd>
          {n(hovered.pt.p.v)}
          {#if hovered.pt.p.l}<span class="tag low">low blow</span>
          {:else if hovered.pt.p.c}<span class="tag crit">crit</span>{/if}
        </dd>
        {#if hovered.pt.p.h !== undefined}
          <dt>Hits</dt><dd>{n(hovered.pt.p.h)}</dd>
        {/if}
        {#if hovered.pt.p.n}
          <dt>Creature</dt><dd class="tip-dim">{hovered.pt.p.n}</dd>
        {/if}
        <dt>Frame</dt><dd class="tip-dim">{hovered.pt.p.f}</dd>
      {/if}
    </dl>
  </div>
{/if}

<style>
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }
  .spread-card { max-width: 900px; }
  .spread-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.4rem;
  }
  h2 { font-size: 0.95rem; margin: 0; font-weight: 600; }
  .plot-title {
    font-size: 0.68rem; font-weight: 600; color: var(--text3); margin: 0.9rem 0 0.1rem;
    text-transform: uppercase; letter-spacing: 0.06em;
  }
  .btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); cursor: pointer; font-size: 0.8rem; padding: 0.35rem 0.75rem;
  }
  .btn:hover { border-color: var(--text3); }
  .btn.ghost { background: transparent; color: var(--text2); }
  .btn.small { font-size: 0.72rem; padding: 0.25rem 0.55rem; }

  .state { padding: 2rem 0; text-align: center; color: var(--text2); font-family: var(--mono, monospace); font-size: 0.8rem; }
  .state.err { color: var(--red); }

  /* ── Plot ─────────────────────────────────────────────────────────────── */
  svg { display: block; overflow: visible; }
  .grid { stroke: var(--border); stroke-width: 1; }
  .tick, .xlab {
    fill: var(--text3); font-size: 10px;
    font-family: var(--mono, monospace); font-variant-numeric: tabular-nums;
  }
  .xlab { font-family: inherit; font-size: 11px; }
  .xlab.on { fill: var(--text); }

  /* The box is the summary and stays recessive; the dots are the data. */
  .box-fill { fill: rgba(148, 163, 184, 0.08); }
  .box-line { fill: none; stroke: var(--text3); stroke-width: 1; }
  .whisker { stroke: var(--text3); stroke-width: 1; }
  .median { stroke: var(--text); stroke-width: 2; }
  .dot { fill: #60a5fa; fill-opacity: 0.36; }
  .dot.crit { fill: var(--red); fill-opacity: 0.88; }
  .dot.low { fill: var(--amber); fill-opacity: 0.95; }
  .cat.on .dot { fill-opacity: 0.62; }
  .cat.on .dot.crit, .cat.on .dot.low { fill-opacity: 1; }
  .halo { fill: none; stroke: var(--text); stroke-width: 1.5; }

  .legend { display: flex; gap: 0.9rem; padding-left: 60px; }
  .key { font-size: 0.7rem; color: var(--text3); }
  .key::before {
    content: ''; display: inline-block; width: 7px; height: 7px; border-radius: 50%;
    margin-right: 0.35rem; vertical-align: middle;
  }
  .k-plain::before { background: #60a5fa; opacity: 0.6; }
  .k-crit::before { background: var(--red); }
  .k-low::before { background: var(--amber); border-radius: 1px; transform: rotate(45deg); }

  /* ── Table view ───────────────────────────────────────────────────────── */
  .table-wrap { overflow-x: auto; }
  .spread-table {
    width: 100%; min-width: 560px; table-layout: fixed;
    border-collapse: collapse; font-family: var(--mono, monospace); font-size: 0.72rem;
  }
  .c-src { width: 19.5%; }
  .c-val { width: 11%; }   /* min, q1, median, q3, max */
  .c-n   { width: 8.5%; }  /* n, crits, low blow */
  .spread-table th, .spread-table td {
    text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .spread-table th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  .spread-table td { color: var(--text2); }
  .spread-table .num { text-align: right; font-variant-numeric: tabular-nums; }

  /* ── Tooltip ──────────────────────────────────────────────────────────── */
  .tip {
    position: fixed; z-index: 3500; pointer-events: none;
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 8px;
    padding: 0.5rem 0.65rem; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
    font-size: 0.72rem; color: var(--text2); min-width: 200px;
  }
  .tip strong { color: var(--text); font-size: 0.78rem; }
  .tip-words { display: block; color: var(--text3); font-family: var(--mono, monospace); font-size: 0.68rem; margin-bottom: 0.3rem; }
  .tip dl { display: grid; grid-template-columns: auto 1fr; gap: 1px 0.6rem; margin: 0; }
  .tip dt { color: var(--text3); }
  .tip dd { margin: 0; color: var(--text); font-variant-numeric: tabular-nums; }
  .tip-dim { color: var(--text3); }
  .tag { font-size: 0.62rem; text-transform: uppercase; letter-spacing: 0.04em; margin-left: 0.3rem; }
  .tag.crit { color: var(--red); }
  .tag.low { color: var(--amber); }
</style>
