<script lang="ts">
  import { api, type CastGap, type CastIntervalData, type CastIntervalRow } from './api'
  import { clip, layout, pick, type Cat, type Placed } from './boxplot'

  export let name: string
  export let player: string | null = null

  let data: CastIntervalData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''
  let asTable = false

  async function load(video: string, who: string | null) {
    loading = true
    error = ''
    try {
      const r = await api.castIntervals(video, who ?? undefined)
      data = r
      if (!r.ready) error = r.reason ?? 'No spell data.'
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

  $: rows = data?.rows ?? []
  $: maxGap = data?.max_gap ?? 60
  // Too few gaps for a box is too few for a distribution; those stay in the table.
  $: plotted = rows.filter((r) => r.box)
  $: sparse = rows.length - plotted.length

  // ── Layout ──────────────────────────────────────────────────────────────────
  const H = 340
  let width = 760                          // bound to the card, so the SVG reflows

  $: plot = layout<CastIntervalRow, CastGap>(plotted, width, {
    height: H,
    label: (r) => r.source,
    box: (r) => r.box,
    points: (r) => r.points,
    value: (p) => p.v,
    pad: { t: 26 },                        // room for the row of averages
  })

  // ── Hover ───────────────────────────────────────────────────────────────────
  type Hover = { cat: Cat<CastIntervalRow, CastGap>; pt: Placed<CastGap> | null }
  let hovered: Hover | null = null
  let tipX = 0
  let tipY = 0

  function onMove(e: MouseEvent) {
    hovered = pick(plot, e)
    tipX = Math.min(e.clientX + 14, window.innerWidth - 250)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => x.toLocaleString()
  const s = (x: number) => `${x.toFixed(1)}s`
  const lo = (r: CastIntervalRow) => Math.min(...r.points.map((p) => p.v))
  const hi = (r: CastIntervalRow) => Math.max(...r.points.map((p) => p.v))
</script>

<div class="card gap-card">
  <div class="gap-head">
    <h2>Time between casts</h2>
    <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
      {asTable ? 'Chart' : 'Numbers'}
    </button>
  </div>

  {#if loading}
    <div class="state">Loading time between casts…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !rows.length}
    <div class="state">No spell was cast twice within {maxGap}s in this hunt.</div>
  {:else if asTable}
    <div class="table-wrap">
      <table class="gap-table">
        <colgroup><col style="width: 24%" /></colgroup>
        <thead>
          <tr>
            <th>source</th><th class="num">gaps</th><th class="num">average</th>
            <th class="num">min</th><th class="num">q1</th><th class="num">median</th>
            <th class="num">q3</th><th class="num">max</th><th class="num">over {maxGap}s</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as r (r.source)}
            <tr>
              <td>{r.source}</td>
              <td class="num">{n(r.n)}</td>
              <td class="num">{s(r.mean)}</td>
              <td class="num">{s(lo(r))}</td>
              <td class="num">{r.box ? s(r.box.q1) : '—'}</td>
              <td class="num">{s(r.median)}</td>
              <td class="num">{r.box ? s(r.box.q3) : '—'}</td>
              <td class="num">{s(hi(r))}</td>
              <td class="num">{n(r.over)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <div class="plots" bind:clientWidth={width}>
      {#if plotted.length}
      <svg viewBox="0 0 {plot.w} {H}" width={plot.w} height={H} role="img"
           aria-label="Seconds between consecutive casts, per spell"
           on:mousemove={onMove} on:mouseleave={() => (hovered = null)}>
        <!-- Grid + y axis -->
        {#each plot.ticks as t}
          <line class="grid" x1={plot.pad.l} x2={plot.pad.l + plot.plotW}
                y1={plot.y(t)} y2={plot.y(t)} />
          <text class="tick" x={plot.pad.l - 8} y={plot.y(t) + 3.5} text-anchor="end">{t}s</text>
        {/each}

        {#each plot.cats as cat, i (cat.row.source)}
          {@const on = hovered?.cat.row.source === cat.row.source}
          {@const my = plot.y(cat.row.mean)}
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

            {#each cat.layers.all as pl}<circle class="dot" cx={pl.x} cy={pl.y} r="2.1" />{/each}

            <!-- The summary rides above the dots, or a thousand of them bury it. -->
            {#if cat.box}
              <rect class="box-line" x={cat.cx - cat.half} y={cat.box.q3}
                    width={cat.half * 2} height={Math.max(1, cat.box.q1 - cat.box.q3)} rx="2" />
              <line class="median" x1={cat.cx - cat.half} x2={cat.cx + cat.half}
                    y1={cat.box.med} y2={cat.box.med} />
            {/if}
            <rect class="mean" x={cat.cx - 4} y={my - 4} width="8" height="8"
                  transform="rotate(45 {cat.cx} {my})" />
          </g>
          <text class="avg" x={cat.cx} y="12" text-anchor="middle">{s(cat.row.mean)}</text>
          <text class="xlab" class:on x={cat.cx} text-anchor="middle"
                y={plot.pad.t + plot.plotH + 16 + (plot.stagger && i % 2 ? 15 : 0)}
          >{clip(cat.row.source, plot.maxChars)}</text>
        {/each}

        {#if hovered?.pt}
          <circle class="halo" cx={hovered.pt.x} cy={hovered.pt.y} r="5.5" />
        {/if}
      </svg>
      {/if}
      <p class="note">
        <span class="mark">◆</span> average, also along the top. Gaps over {maxGap}s are left out.
        {#if sparse}{sparse} rarely repeated {sparse === 1 ? 'spell is' : 'spells are'} only in Numbers.{/if}
      </p>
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
      <dt>Average</dt><dd>{s(hovered.cat.row.mean)}</dd>
      <dt>Median</dt><dd>{s(hovered.cat.row.median)}</dd>
      {#if hovered.cat.row.box}
        <dt>Q1 – Q3</dt>
        <dd>{s(hovered.cat.row.box.q1)} – {s(hovered.cat.row.box.q3)}</dd>
      {/if}
      <dt>Gaps</dt><dd>{n(hovered.cat.row.n)}</dd>
      <dt>Over {maxGap}s</dt><dd>{n(hovered.cat.row.over)}</dd>
      {#if hovered.pt}
        <dt>This gap</dt><dd>{s(hovered.pt.p.v)}</dd>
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
  .gap-card { max-width: 900px; }
  .gap-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.4rem;
  }
  h2 { font-size: 0.95rem; margin: 0; font-weight: 600; }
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
  .cat.on .dot { fill-opacity: 0.62; }
  .mean { fill: var(--amber); stroke: var(--surface); stroke-width: 1; }
  .avg { fill: var(--text2); font-size: 10px; font-family: var(--mono, monospace); font-variant-numeric: tabular-nums; }
  .halo { fill: none; stroke: var(--text); stroke-width: 1.5; }

  .note { margin: 0.5rem 0 0; font-size: 0.72rem; color: var(--text3); }
  .note .mark { color: var(--amber); }

  /* ── Table view ───────────────────────────────────────────────────────── */
  .table-wrap { overflow-x: auto; }
  .gap-table {
    width: 100%; min-width: 560px; table-layout: fixed;
    border-collapse: collapse; font-family: var(--mono, monospace); font-size: 0.72rem;
  }
  .gap-table th, .gap-table td {
    text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .gap-table th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  .gap-table td { color: var(--text2); }
  .gap-table .num { text-align: right; font-variant-numeric: tabular-nums; }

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
</style>
