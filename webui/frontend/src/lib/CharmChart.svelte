<script lang="ts">
  import { api, type CharmUsageData, type CharmUsageRow } from './api'

  export let name: string
  export let player: string | null = null

  let data: CharmUsageData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''
  let asTable = false

  async function load(video: string, who: string | null) {
    loading = true
    error = ''
    try {
      const r = await api.charmUsage(video, who ?? undefined)
      data = r
      if (!r.ready) error = r.reason ?? 'No charm data.'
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

  // Both charts share this order so a charm sits on the same line in each.
  $: rows = data?.rows ?? []
  $: maxTriggers = Math.max(0, ...rows.map((r) => r.triggers))
  // The rate scale has to clear the tier marks too, or a run of bad luck pushes
  // the reference ticks off the end of the track.
  $: maxRate = Math.max(
    0.0001,
    ...rows.map((r) => r.rate ?? 0),
    ...rows.flatMap((r) => (r.expected ?? []).map((e) => e / 100)),
  )
  $: hasProc = rows.some((r) => r.kind === 'proc')
  $: hasCrit = rows.some((r) => r.kind === 'crit')

  // ── Tooltip ─────────────────────────────────────────────────────────────────
  let hovered: CharmUsageRow | null = null
  let tipX = 0
  let tipY = 0

  function onRowMove(e: MouseEvent, r: CharmUsageRow) {
    hovered = r
    tipX = Math.min(e.clientX + 14, window.innerWidth - 300)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => x.toLocaleString()
  const rate = (x: number | null) => (x === null ? '—' : `${(x * 100).toFixed(2)}%`)
  const tiers = (e: number[] | null) => (e ? e.map((t) => `${t}%`).join(' / ') : '—')

  function compact(x: number): string {
    if (x >= 1_000_000) return `${(x / 1_000_000).toFixed(x >= 10_000_000 ? 1 : 2)}M`
    if (x >= 10_000) return `${(x / 1000).toFixed(0)}k`
    return n(x)
  }

  const unit = (r: CharmUsageRow) => (r.kind === 'proc' ? 'creature hit' : 'attack')
</script>

<div class="card charm-card">
  <div class="charm-head">
    <div>
      <h2>Charms</h2>
      <p class="sub">
        How often each charm fired{player ? ` · ${player}` : ''}, and how often it
        fired per roll it got
      </p>
    </div>
    <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
      {asTable ? 'Chart' : 'Numbers'}
    </button>
  </div>

  {#if loading}
    <div class="state">Loading charms…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !rows.length}
    <div class="state">No charm triggered in this hunt.</div>
  {:else if asTable}
    <div class="table-wrap">
      <table class="charm-table">
        <thead>
          <tr>
            <th>charm</th><th>type</th><th>creature</th>
            <th class="num">triggers</th><th class="num">hits</th>
            <th class="num">rolls</th><th class="num">rate</th>
            <th class="num">tiers</th><th class="num">damage</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as r (r.charm)}
            <tr>
              <td>{r.label}</td>
              <td class="dim">{r.kind}</td>
              <td class="dim">{r.creature}</td>
              <td class="num">{n(r.triggers)}</td>
              <td class="num">{n(r.hits)}</td>
              <td class="num">{n(r.opportunities)}</td>
              <td class="num">{rate(r.rate)}</td>
              <td class="num dim">{tiers(r.expected)}</td>
              <td class="num">{r.kind === 'proc' ? n(r.damage) : '—'}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <div class="charts-wrap">
    <div class="charts" on:mouseleave={() => (hovered = null)} role="list">
      <div class="chart-heads" aria-hidden="true">
        <span></span>
        <span class="col-head">Triggers</span>
        <span></span>
        <span class="col-head">Trigger rate</span>
        <span></span>
      </div>
      {#each rows as r (r.charm)}
        <div class="bar-row" class:crit={r.kind === 'crit'} role="listitem"
             on:mousemove={(e) => onRowMove(e, r)}>
          <span class="bar-label" title="{r.label} — {r.creature}">{r.label}</span>

          <span class="bar-track">
            <span class="bar-fill" class:hot={hovered?.charm === r.charm}
                  style="width:{maxTriggers > 0 ? (r.triggers / maxTriggers) * 100 : 0}%"
                  aria-label="{r.label}: {n(r.triggers)} triggers"></span>
          </span>
          <span class="bar-value">{n(r.triggers)}</span>

          <span class="bar-track">
            {#each r.expected ?? [] as tier}
              <span class="tier-tick" style="left:{(tier / 100 / maxRate) * 100}%"
                    title="tier chance {tier}%"></span>
            {/each}
            <span class="bar-fill" class:hot={hovered?.charm === r.charm}
                  style="width:{((r.rate ?? 0) / maxRate) * 100}%"
                  aria-label="{r.label}: {rate(r.rate)} trigger rate"></span>
          </span>
          <span class="bar-value">{rate(r.rate)}</span>
        </div>
      {/each}
    </div>
    </div>
  {/if}

  {#if !loading && !error && rows.length}
    <div class="notes">
      {#if hasProc}
        <p class="note">
          <span class="note-key dot-proc">Proc charms</span>
          roll per creature hit and log their own damage instance — one bar unit
          each. Rolls include hits swallowed by a proc kill, since the charm lands
          before the hit that spawned it.
        </p>
      {/if}
      {#if hasProc || hasCrit}
        <p class="note">
          <span class="note-key">Rolls</span>
          count attacks only. Damage reflection is a passive counter-hit that
          rolls nothing — it never crits and never carries a charm tag — and it
          can be half a melee character's damage rows, so counting it would halve
          every rate here.
        </p>
      {/if}
      {#if hasCrit}
        <p class="note">
          <span class="note-key dot-crit">Crit charms</span>
          roll once per attack and then apply to every creature of that type it
          hit, so all the tagged hits of one attack count as one trigger. Savage
          Blow has no roll of its own — every crit on its creature is tagged, so
          its rate is the character's crit rate.
        </p>
      {/if}
      <p class="note-foot">
        Ticks on the rate bars mark the charm's per-tier chance. Rates still read
        a little low: hits under the pipeline's minimum damage never reach the DB,
        and a teammate's proc kill swallows our hit without leaving a row we can
        count.
      </p>
    </div>
  {/if}
</div>

{#if hovered && !asTable}
  <div class="tip" style="left:{tipX}px; top:{tipY}px">
    <strong>{hovered.label}</strong>
    <span class="tip-words">{hovered.creature} · {hovered.kind} charm</span>
    <dl>
      <dt>Triggers</dt><dd>{n(hovered.triggers)}</dd>
      {#if hovered.kind === 'crit'}
        <dt>Hits</dt><dd>{n(hovered.hits)} <span class="tip-dim">amplified</span></dd>
      {:else}
        <dt>Damage</dt><dd>{compact(hovered.damage)}</dd>
      {/if}
      <dt>Rolls</dt><dd>{n(hovered.opportunities)} <span class="tip-dim">({unit(hovered)})</span></dd>
      <dt>Rate</dt><dd>{rate(hovered.rate)}</dd>
      <dt>Tiers</dt><dd class="tip-dim">{tiers(hovered.expected)}</dd>
    </dl>
  </div>
{/if}

<style>
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }
  .charm-card { max-width: 900px; }
  .charm-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.9rem;
  }
  h2 { font-size: 0.95rem; margin: 0 0 0.2rem; font-weight: 600; }
  .sub { margin: 0; font-size: 0.74rem; color: var(--text3); }
  .btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); cursor: pointer; font-size: 0.8rem; padding: 0.35rem 0.75rem;
  }
  .btn:hover { border-color: var(--text3); }
  .btn.ghost { background: transparent; color: var(--text2); }
  .btn.small { font-size: 0.72rem; padding: 0.25rem 0.55rem; }

  .state { padding: 2rem 0; text-align: center; color: var(--text2); font-family: var(--mono, monospace); font-size: 0.8rem; }
  .state.err { color: var(--red); }

  /* ── Bars ─────────────────────────────────────────────────────────────────
     Two charts, one grid: sharing the label column keeps a charm on the same
     line in both, so counts and rates can be read against each other. */
  .charts-wrap { overflow-x: auto; }
  .charts { display: flex; flex-direction: column; gap: 6px; min-width: 480px; }
  .chart-heads, .bar-row {
    display: grid;
    grid-template-columns: minmax(84px, 132px) 1fr 48px 1fr 58px;
    align-items: center; gap: 0.6rem;
  }
  .chart-heads { margin-bottom: 0.15rem; }
  .col-head {
    font-size: 0.62rem; color: var(--text3); text-transform: uppercase;
    letter-spacing: 0.06em; font-weight: 600;
  }
  .bar-label {
    font-size: 0.76rem; color: var(--text2); text-align: right;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .bar-track { position: relative; display: block; height: 14px; }
  .bar-fill {
    display: block; height: 100%; min-width: 2px;
    background: var(--blue); border-radius: 0 4px 4px 0;
    transition: width 140ms ease-out;
  }
  .bar-fill.hot { background: #60a5fa; }
  .bar-row.crit .bar-fill { background: var(--amber); }
  .bar-row.crit .bar-fill.hot { background: #fbbf24; }
  /* Reference mark for the charm's chance at each tier. */
  .tier-tick {
    position: absolute; top: -2px; bottom: -2px; width: 1px;
    background: var(--border2);
  }
  .bar-value {
    font-family: var(--mono, monospace); font-size: 0.72rem; color: var(--text2);
    font-variant-numeric: tabular-nums; text-align: right;
  }
  .bar-row:hover .bar-label, .bar-row:hover .bar-value { color: var(--text); }

  .notes { margin-top: 1rem; padding-top: 0.7rem; border-top: 1px solid var(--border); }
  .note { margin: 0 0 0.35rem; font-size: 0.74rem; color: var(--text3); }
  .note-key { color: var(--text2); font-weight: 600; margin-right: 0.35rem; }
  .note-key::before {
    content: ''; display: inline-block; width: 7px; height: 7px; border-radius: 2px;
    margin-right: 0.35rem; vertical-align: middle;
  }
  .dot-proc::before { background: var(--blue); }
  .dot-crit::before { background: var(--amber); }
  .note-foot { margin: 0.4rem 0 0; font-size: 0.72rem; color: var(--text3); font-style: italic; }

  /* ── Table view ───────────────────────────────────────────────────────── */
  .table-wrap { overflow-x: auto; }
  .charm-table { width: 100%; border-collapse: collapse; font-family: var(--mono, monospace); font-size: 0.72rem; }
  .charm-table th, .charm-table td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  .charm-table th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  .charm-table td { color: var(--text2); }
  .charm-table td.dim { color: var(--text3); }
  .charm-table .num { text-align: right; font-variant-numeric: tabular-nums; }

  /* ── Tooltip ──────────────────────────────────────────────────────────── */
  .tip {
    position: fixed; z-index: 3500; pointer-events: none;
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 8px;
    padding: 0.5rem 0.65rem; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
    font-size: 0.72rem; color: var(--text2); min-width: 210px;
  }
  .tip strong { color: var(--text); font-size: 0.78rem; }
  .tip-words { display: block; color: var(--text3); font-family: var(--mono, monospace); font-size: 0.68rem; margin-bottom: 0.3rem; }
  .tip dl { display: grid; grid-template-columns: auto 1fr; gap: 1px 0.6rem; margin: 0; }
  .tip dt { color: var(--text3); }
  .tip dd { margin: 0; color: var(--text); font-variant-numeric: tabular-nums; }
  .tip-dim { color: var(--text3); font-variant-numeric: tabular-nums; }
</style>
