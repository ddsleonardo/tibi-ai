<script lang="ts">
  import { api, type CreatureHealingData, type HealRow, type HealPoint } from './api'
  import { clip, layout, pick, type Cat, type Placed } from './boxplot'

  export let name: string

  let data: CreatureHealingData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''
  let asTable = false

  async function load(video: string) {
    loading = true
    error = ''
    try {
      const r = await api.creatureHealing(video)
      data = r
      if (!r.ready) error = r.reason ?? 'No healing data.'
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    } finally {
      loading = false
    }
  }

  $: if (name !== loadedKey) {
    loadedKey = name
    load(name)
  }

  $: rows = data?.rows ?? []

  // ── Layout ──────────────────────────────────────────────────────────────────
  const H = 340
  let width = 760                          // bound to the card, so the SVG reflows

  type HealCat = Cat<HealRow, HealPoint>

  // One population per creature, so the dots spread both ways off the axis.
  $: plot = layout<HealRow, HealPoint>(rows, width, {
    height: H,
    label: (r) => r.creature,
    box: (r) => r.box,
    points: (r) => r.points,
    value: (p) => p.v,
  })

  // ── Hover ───────────────────────────────────────────────────────────────────
  let hovered: { cat: HealCat; pt: Placed<HealPoint> | null } | null = null
  let tipX = 0
  let tipY = 0

  function onMove(e: MouseEvent) {
    hovered = pick(plot, e)
    tipX = Math.min(e.clientX + 14, window.innerWidth - 250)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => Math.round(x).toLocaleString()
  const lo = (r: HealRow) => Math.min(...r.points.map((p) => p.v))
  const hi = (r: HealRow) => Math.max(...r.points.map((p) => p.v))
  $: totalHealed = rows.reduce((s, r) => s + r.total, 0)
  $: totalHeals = rows.reduce((s, r) => s + r.n, 0)
</script>

<div class="card spread-card">
  <div class="spread-head">
    <h2>Creature healing</h2>
    {#if rows.length}
      <div class="head-right">
        <span class="sub">
          {n(totalHeals)} heals · {n(totalHealed)} hp undone
        </span>
        <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
          {asTable ? 'Chart' : 'Numbers'}
        </button>
      </div>
    {/if}
  </div>

  {#if loading}
    <div class="state">Loading creature healing…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !rows.length}
    <div class="state">No creature healed itself in this hunt.</div>
  {:else if asTable}
    <div class="table-wrap">
      <table class="spread-table">
        <colgroup>
          <col class="c-src" /><col class="c-n" />
          <col span="5" class="c-val" /><col class="c-total" />
        </colgroup>
        <thead>
          <tr>
            <th>creature</th><th class="num">heals</th><th class="num">min</th>
            <th class="num">q1</th><th class="num">median</th><th class="num">q3</th>
            <th class="num">max</th><th class="num">total hp</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as r (r.creature)}
            <tr>
              <td>{r.creature}</td>
              <td class="num">{n(r.n)}</td>
              <td class="num">{n(lo(r))}</td>
              <td class="num">{r.box ? n(r.box.q1) : '—'}</td>
              <td class="num">{n(r.median)}</td>
              <td class="num">{r.box ? n(r.box.q3) : '—'}</td>
              <td class="num">{n(hi(r))}</td>
              <td class="num">{n(r.total)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <div class="plots" bind:clientWidth={width}>
      <svg viewBox="0 0 {plot.w} {H}" width={plot.w} height={H} role="img"
           aria-label="Hitpoints healed per self-heal, per creature"
           on:mousemove={onMove} on:mouseleave={() => (hovered = null)}>
        <!-- Grid + y axis -->
        {#each plot.ticks as t}
          {@const y = plot.y(t)}
          <line class="grid" x1={plot.pad.l} x2={plot.pad.l + plot.plotW} y1={y} y2={y} />
          <text class="tick" x={plot.pad.l - 8} y={y + 3.5} text-anchor="end">{n(t)}</text>
        {/each}

        {#each plot.cats as cat (cat.row.creature)}
          {@const on = hovered?.cat.row.creature === cat.row.creature}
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

            <!-- Outline and median ride above the dots, or a busy creature's
                 cloud would bury its own summary. -->
            {#if cat.box}
              <rect class="box-line" x={cat.cx - cat.half} y={cat.box.q3}
                    width={cat.half * 2} height={Math.max(1, cat.box.q1 - cat.box.q3)} rx="2" />
              <line class="median" x1={cat.cx - cat.half} x2={cat.cx + cat.half}
                    y1={cat.box.med} y2={cat.box.med} />
            {/if}
          </g>
        {/each}

        <!-- x labels -->
        {#each plot.cats as cat, i (cat.row.creature)}
          {@const on = hovered?.cat.row.creature === cat.row.creature}
          {@const ly = plot.pad.t + plot.plotH + 16 + (plot.stagger && i % 2 ? 15 : 0)}
          <text class="xlab" class:on x={cat.cx} y={ly} text-anchor="middle"
          >{clip(cat.row.creature, plot.maxChars)}</text>
        {/each}

        {#if hovered?.pt}
          <circle class="halo" cx={hovered.pt.x} cy={hovered.pt.y} r="5.5" />
        {/if}
      </svg>
      <p class="note">Hitpoints restored per self-heal. One box per creature.</p>
    </div>
  {/if}
</div>

{#if hovered && !asTable}
  <div class="tip" style="left:{tipX}px; top:{tipY}px">
    <strong>{hovered.cat.row.creature}</strong>
    <dl>
      <dt>Heals</dt><dd>{n(hovered.cat.row.n)}</dd>
      <dt>Median</dt><dd>{n(hovered.cat.row.median)}</dd>
      {#if hovered.cat.row.box}
        <dt>Q1 – Q3</dt>
        <dd>{n(hovered.cat.row.box.q1)} – {n(hovered.cat.row.box.q3)}</dd>
      {/if}
      <dt>Total</dt><dd>{n(hovered.cat.row.total)}</dd>
      {#if hovered.pt}
        <dt>Heal</dt><dd>{n(hovered.pt.p.v)}</dd>
        {#if hovered.pt.p.t}
          <dt>Time</dt><dd class="tip-dim">{hovered.pt.p.t}</dd>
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
  .head-right { display: flex; align-items: center; gap: 0.7rem; }
  .sub { color: var(--text3); font-size: 0.72rem; font-family: var(--mono, monospace); }
  h2 { font-size: 0.95rem; margin: 0; font-weight: 600; }
  .note { color: var(--text3); font-size: 0.7rem; margin: 0.2rem 0 0; padding-left: 60px; }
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
  /* Green, against the damage chart's blue: this is hitpoints going back up. */
  .dot { fill: #34d399; fill-opacity: 0.4; }
  .cat.on .dot { fill-opacity: 0.7; }
  .halo { fill: none; stroke: var(--text); stroke-width: 1.5; }

  /* ── Table view ───────────────────────────────────────────────────────── */
  .table-wrap { overflow-x: auto; }
  .spread-table {
    width: 100%; min-width: 560px; table-layout: fixed;
    border-collapse: collapse; font-family: var(--mono, monospace); font-size: 0.72rem;
  }
  .c-src   { width: 22%; }
  .c-val   { width: 10.5%; }  /* min, q1, median, q3, max */
  .c-n     { width: 8.5%; }
  .c-total { width: 17%; }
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
  .tip dl { display: grid; grid-template-columns: auto 1fr; gap: 1px 0.6rem; margin: 0; }
  .tip dt { color: var(--text3); }
  .tip dd { margin: 0; color: var(--text); font-variant-numeric: tabular-nums; }
  .tip-dim { color: var(--text3); }
</style>
