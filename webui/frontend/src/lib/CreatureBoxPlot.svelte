<script lang="ts">
  /**
   * One box per creature, dots for the individual events — the Summary tab's
   * chart shape. Presentation only: the caller fetches its own rows and names
   * what they are, so a self-heal chart and a mana-drain chart stay one picture
   * the reader learns once.
   *
   * Rows carrying a ``player`` split a creature into one box per player, keeps
   * that creature's boxes adjacent (the caller orders them) and colours the
   * dots by player instead of by ``tone``.
   */
  import type { CreatureBoxRow, CreatureBoxPoint } from './api'
  import { clip, layout, pick, type Cat, type Placed } from './boxplot'

  export let title: string
  export let rows: CreatureBoxRow[] = []
  export let loading = false
  export let error = ''
  export let emptyText = 'Nothing to show for this hunt.'
  /** Drives the dot colour: hitpoints coming back vs mana going away. */
  export let tone: 'heal' | 'drain' = 'heal'
  export let eventNoun: string           // "heals", "drains" — the count column
  export let eventLabel: string          // "Heal", "Drain" — one point, in the tooltip
  export let totalNoun: string           // "hp undone", "mana lost" — the header sub
  export let totalLabel: string          // "total hp", "total mana" — the table column
  export let note: string
  export let ariaLabel: string

  let asTable = false

  // ── Series ──────────────────────────────────────────────────────────────────
  // A creature can hold several boxes now, so identity is the pair, not the name.
  const keyOf = (r: CreatureBoxRow) => (r.player ? `${r.creature}|${r.player}` : r.creature)

  // Cyan first, so a one-player hunt keeps the mana colour the chart was built
  // around; the rest are far enough apart to survive being read at dot size.
  const PLAYER_COLOURS = ['#38bdf8', '#c084fc', '#f59e0b', '#f472b6', '#a3e635']
  $: players = [...new Set(rows.map((r) => r.player).filter((p): p is string => !!p))]
  $: colourOf = (r: CreatureBoxRow) =>
    (r.player ? PLAYER_COLOURS[players.indexOf(r.player) % PLAYER_COLOURS.length] : null)

  // ── Layout ──────────────────────────────────────────────────────────────────
  const H = 340
  let width = 760                          // bound to the card, so the SVG reflows

  type BoxCat = Cat<CreatureBoxRow, CreatureBoxPoint>

  // One population per creature, so the dots spread both ways off the axis.
  $: plot = layout<CreatureBoxRow, CreatureBoxPoint>(rows, width, {
    height: H,
    label: (r) => r.creature,
    box: (r) => r.box,
    points: (r) => r.points,
    value: (p) => p.v,
  })

  // ── Hover ───────────────────────────────────────────────────────────────────
  let hovered: { cat: BoxCat; pt: Placed<CreatureBoxPoint> | null } | null = null
  let tipX = 0
  let tipY = 0

  function onMove(e: MouseEvent) {
    hovered = pick(plot, e)
    tipX = Math.min(e.clientX + 14, window.innerWidth - 250)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => Math.round(x).toLocaleString()
  const lo = (r: CreatureBoxRow) => Math.min(...r.points.map((p) => p.v))
  const hi = (r: CreatureBoxRow) => Math.max(...r.points.map((p) => p.v))
  $: grandTotal = rows.reduce((s, r) => s + r.total, 0)
  $: eventCount = rows.reduce((s, r) => s + r.n, 0)
</script>

<div class="card spread-card">
  <div class="spread-head">
    <h2>{title}</h2>
    {#if rows.length}
      <div class="head-right">
        <span class="sub">
          {n(eventCount)} {eventNoun} · {n(grandTotal)} {totalNoun}
        </span>
        <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
          {asTable ? 'Chart' : 'Numbers'}
        </button>
      </div>
    {/if}
  </div>

  {#if loading}
    <div class="state">Loading {title.toLowerCase()}…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !rows.length}
    <div class="state">{emptyText}</div>
  {:else if asTable}
    <div class="table-wrap">
      <table class="spread-table">
        <colgroup>
          <col class="c-src" />
          {#if players.length}<col class="c-src" />{/if}
          <col class="c-n" />
          <col span="5" class="c-val" /><col class="c-total" />
        </colgroup>
        <thead>
          <tr>
            <th>creature</th>
            {#if players.length}<th>player</th>{/if}
            <th class="num">{eventNoun}</th><th class="num">min</th>
            <th class="num">q1</th><th class="num">median</th><th class="num">q3</th>
            <th class="num">max</th><th class="num">{totalLabel}</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as r (keyOf(r))}
            <tr>
              <td>{r.creature}</td>
              {#if players.length}<td>{r.player}</td>{/if}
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
           aria-label={ariaLabel}
           on:mousemove={onMove} on:mouseleave={() => (hovered = null)}>
        <!-- Grid + y axis -->
        {#each plot.ticks as t}
          {@const y = plot.y(t)}
          <line class="grid" x1={plot.pad.l} x2={plot.pad.l + plot.plotW} y1={y} y2={y} />
          <text class="tick" x={plot.pad.l - 8} y={y + 3.5} text-anchor="end">{n(t)}</text>
        {/each}

        {#each plot.cats as cat (keyOf(cat.row))}
          {@const on = hovered ? keyOf(hovered.cat.row) === keyOf(cat.row) : false}
          {@const fill = colourOf(cat.row)}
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

            {#each cat.layers.all as pl}
              <circle class="dot" class:drain={tone === 'drain'} cx={pl.x} cy={pl.y} r="2.1"
                      style={fill ? `fill:${fill}` : null} />
            {/each}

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

        <!-- x labels: the creature, once per box. Which player a box belongs to
             is the dot colour's job, and the legend's. -->
        {#each plot.cats as cat, i (keyOf(cat.row))}
          {@const on = hovered ? keyOf(hovered.cat.row) === keyOf(cat.row) : false}
          {@const ly = plot.pad.t + plot.plotH + 16 + (plot.stagger && i % 2 ? 15 : 0)}
          <text class="xlab" class:on x={cat.cx} y={ly} text-anchor="middle"
          >{clip(cat.row.creature, plot.maxChars)}</text>
        {/each}

        {#if hovered?.pt}
          <circle class="halo" cx={hovered.pt.x} cy={hovered.pt.y} r="5.5" />
        {/if}
      </svg>
      {#if players.length}
        <div class="legend">
          {#each players as p, i}
            <span class="key">
              <i style="background:{PLAYER_COLOURS[i % PLAYER_COLOURS.length]}"></i>{p}
            </span>
          {/each}
        </div>
      {/if}
      <p class="note">{note}</p>
    </div>
  {/if}
</div>

{#if hovered && !asTable}
  <div class="tip" style="left:{tipX}px; top:{tipY}px">
    <strong>{hovered.cat.row.creature}</strong>
    {#if hovered.cat.row.player}
      <span class="tip-sub" style="color:{colourOf(hovered.cat.row)}"
      >{hovered.cat.row.player}</span>
    {/if}
    <dl>
      <dt>{eventNoun}</dt><dd>{n(hovered.cat.row.n)}</dd>
      <dt>Median</dt><dd>{n(hovered.cat.row.median)}</dd>
      {#if hovered.cat.row.box}
        <dt>Q1 – Q3</dt>
        <dd>{n(hovered.cat.row.box.q1)} – {n(hovered.cat.row.box.q3)}</dd>
      {/if}
      <dt>Total</dt><dd>{n(hovered.cat.row.total)}</dd>
      {#if hovered.pt}
        <dt>{eventLabel}</dt><dd>{n(hovered.pt.p.v)}</dd>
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
  .legend { display: flex; gap: 0.9rem; flex-wrap: wrap; padding-left: 60px; }
  .key { color: var(--text3); font-size: 0.7rem; }
  .key i {
    display: inline-block; width: 7px; height: 7px; border-radius: 50%;
    margin-right: 0.35rem; vertical-align: middle;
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
  /* Green, against the damage chart's blue: this is hitpoints going back up.
     Mana drain is cyan — the game's own colour for a mana bar. */
  .dot { fill: #34d399; fill-opacity: 0.4; }
  .dot.drain { fill: #38bdf8; }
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
  .tip-sub { display: block; font-size: 0.7rem; margin-bottom: 0.25rem; }
  .tip dl { display: grid; grid-template-columns: auto 1fr; gap: 1px 0.6rem; margin: 0; }
  .tip dt { color: var(--text3); text-transform: capitalize; }
  .tip dd { margin: 0; color: var(--text); font-variant-numeric: tabular-nums; }
  .tip-dim { color: var(--text3); }
</style>
