<script lang="ts">
  import { api, type CritRatesData, type CritCreatureRow, type CritSpellRow } from './api'

  export let name: string
  export let player: string | null = null

  let data: CritRatesData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''
  let asTable = false
  let withCharms = true   // off leaves only the character's own crit roll

  async function load(video: string, who: string | null) {
    loading = true
    error = ''
    try {
      const r = await api.critRates(video, who ?? undefined)
      data = r
      if (!r.ready) error = r.reason ?? 'No crit data.'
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

  const byRate = (a: { rate: number | null }, b: { rate: number | null }) => (b.rate ?? 0) - (a.rate ?? 0)

  // Low Blow is the one charm that makes a hit crit. It only gets its turn when
  // the attack did not crit by itself, so taking its crits out, and leaving the
  // rolls alone, gives exactly the base rate.
  $: allCreatures = data?.creatures ?? []
  $: allSpells = data?.spells ?? []
  $: creatures = withCharms ? allCreatures : allCreatures.map((r) => {
    const crits = r.crits - r.low_crits
    return { ...r, crits, low_crits: 0, rate: r.attacks ? crits / r.attacks : null }
  }).sort(byRate)
  $: spells = withCharms ? allSpells : allSpells.map((r) => {
    const crits = r.crits - r.low_only
    return { ...r, crits, low_only: 0, rate: r.casts ? crits / r.casts : null }
  }).sort(byRate)
  $: minAttacks = data?.min_creature_attacks ?? 0
  $: minCasts = data?.min_spell_casts ?? 0
  // A ratio over too few rolls is noise, so it stays off the bars — the Numbers
  // view still lists it, marked, rather than dropping it on the floor.
  $: shownCreatures = creatures.filter((r) => r.enough)
  $: shownSpells = spells.filter((r) => r.enough)
  $: thinCreatures = creatures.length - shownCreatures.length
  $: thinSpells = spells.length - shownSpells.length

  // Each chart scales to its own busiest bar, but never tighter than the average
  // mark, or a run of below-average rows would push the reference off the track.
  // Charms stay in the scale when they are off, so bars only shrink by their share.
  $: all = data?.overall
  $: lowAttacks = withCharms ? 0 : allCreatures.reduce((t, r) => t + r.low_crits, 0)
  $: lowCasts = withCharms ? 0 : allSpells.reduce((t, r) => t + r.low_only, 0)
  $: avgAttack = all?.attacks ? (all.attack_crits - lowAttacks) / all.attacks : null
  $: avgCast = all?.casts ? (all.cast_crits - lowCasts) / all.casts : null
  $: creatureMax = Math.max(0.0001, ...allCreatures.filter((r) => r.enough).map((r) => r.rate ?? 0), all?.attack_rate ?? 0)
  $: spellMax = Math.max(0.0001, ...allSpells.filter((r) => r.enough).map((r) => r.rate ?? 0), all?.cast_rate ?? 0)
  $: hasLow = allCreatures.some((r) => r.low_crits > 0) || allSpells.some((r) => r.low_only > 0)

  const width = (v: number | null, max: number) =>
    `${Math.min(100, ((v ?? 0) / max) * 100)}%`

  // ── Tooltip ─────────────────────────────────────────────────────────────────
  // One shape for both charts: only the roll unit and the Low Blow wording differ.
  interface Tip {
    title: string
    sub: string
    unit: string
    rolls: number
    crits: number
    rate: number | null
    low: number
    lowLabel: string
  }
  let hovered: Tip | null = null
  let tipX = 0
  let tipY = 0

  function creatureTip(r: CritCreatureRow): Tip {
    return {
      title: r.name, sub: `per attack · ${n(r.hits)} hits`, unit: 'attacks',
      rolls: r.attacks, crits: r.crits, rate: r.rate,
      low: r.low_crits, lowLabel: 'Low Blow crits',
    }
  }

  function spellTip(r: CritSpellRow): Tip {
    return {
      title: r.source, sub: r.words ? `${r.words} · per cast` : 'per cast', unit: 'casts',
      rolls: r.casts, crits: r.crits, rate: r.rate,
      low: r.low_only, lowLabel: 'Low Blow only',
    }
  }

  function onRowMove(e: MouseEvent, tip: Tip) {
    hovered = tip
    tipX = Math.min(e.clientX + 14, window.innerWidth - 300)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => x.toLocaleString()
  const pct = (x: number | null, digits = 1) =>
    x === null ? '—' : `${(x * 100).toFixed(digits)}%`
  // Low Blow's share of the bar, so the segment splits the crits it caused off
  // the base roll's.
  const lowShare = (low: number, crits: number) => (crits > 0 ? (low / crits) * 100 : 0)
</script>

<div class="card crit-card">
  <div class="crit-head">
    <h2>Critical hits</h2>
    <div class="head-right">
      {#if avgCast !== null}
        <span class="avg-note">{pct(avgCast)} of casts crit</span>
      {/if}
      {#if hasLow}
        <label class="toggle" title="Count the crits caused by the Low Blow charm">
          <input type="checkbox" bind:checked={withCharms} /> Charm procs
        </label>
      {/if}
      <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
        {asTable ? 'Chart' : 'Numbers'}
      </button>
    </div>
  </div>

  {#if loading}
    <div class="state">Loading crit rates…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !creatures.length && !spells.length}
    <div class="state">No attack hits recorded for this player.</div>
  {:else if asTable}
    <div class="table-wrap">
      <table class="crit-table">
        <thead>
          <tr>
            <th>creature</th><th class="num">attacks</th><th class="num">hits</th>
            <th class="num">crit attacks</th>
            {#if withCharms}<th class="num">low blow</th>{/if}<th class="num">rate</th>
          </tr>
        </thead>
        <tbody>
          {#each creatures as r (r.name)}
            <tr class:thin={!r.enough}>
              <td>{r.name}{#if !r.enough}<span class="flag" title="under {minAttacks} attacks — off the chart">*</span>{/if}</td>
              <td class="num">{n(r.attacks)}</td>
              <td class="num dim">{n(r.hits)}</td>
              <td class="num">{n(r.crits)}</td>
              {#if withCharms}<td class="num dim">{r.low_crits ? n(r.low_crits) : '—'}</td>{/if}
              <td class="num">{pct(r.rate)}</td>
            </tr>
          {/each}
        </tbody>
      </table>

      <table class="crit-table">
        <thead>
          <tr>
            <th>spell</th><th class="num">casts</th><th class="num">hits</th>
            <th class="num">crit casts</th>{#if withCharms}<th class="num">low blow</th>{/if}
            <th class="num">rate</th>
          </tr>
        </thead>
        <tbody>
          {#each spells as r (r.source)}
            <tr class:thin={!r.enough}>
              <td>{r.source}{#if !r.enough}<span class="flag" title="under {minCasts} casts — off the chart">*</span>{/if}</td>
              <td class="num">{n(r.casts)}</td>
              <td class="num dim">{n(r.hits)}</td>
              <td class="num">{n(r.crits)}</td>
              {#if withCharms}<td class="num dim">{r.low_only ? n(r.low_only) : '—'}</td>{/if}
              <td class="num">{pct(r.rate)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
      {#if thinCreatures || thinSpells}
        <p class="tbl-note">
          * under {minAttacks} attacks / {minCasts} casts — too few rolls to read as a rate.
        </p>
      {/if}
    </div>
  {:else}
    <div class="charts-wrap">
      <!-- Per creature: an attack counts once per creature it landed on, so an
           area spell is one roll per species, not one per hit. Low Blow's own
           roll is what separates its creature from the rest. -->
      <div class="block">
        <div class="block-head">
          <h3>Per creature</h3>
          <span class="block-sub">crit attacks per attack · min {minAttacks} attacks</span>
        </div>
        {#if !shownCreatures.length}
          <div class="state small">No creature reached {minAttacks} attacks — see Numbers.</div>
        {:else}
          <div class="chart" on:mouseleave={() => (hovered = null)} role="list">
            <div class="chart-heads" aria-hidden="true">
              <span></span><span class="col-head">Crit rate</span><span></span>
              <span class="col-head num">attacks</span>
            </div>
            {#each shownCreatures as r (r.name)}
              <div class="bar-row" role="listitem"
                   on:mousemove={(e) => onRowMove(e, creatureTip(r))}>
                <span class="bar-label" title={r.name}>{r.name}</span>
                <span class="bar-track">
                  {#if avgAttack !== null}
                    <span class="avg-tick" style="left:{width(avgAttack, creatureMax)}"
                          title="hunt average {pct(avgAttack)}"></span>
                  {/if}
                  <span class="bar-fill" class:hot={hovered?.title === r.name}
                        style="width:{width(r.rate, creatureMax)}"
                        aria-label="{r.name}: {pct(r.rate)} of {n(r.attacks)} attacks">
                    {#if r.low_crits}
                      <span class="bar-low" style="width:{lowShare(r.low_crits, r.crits)}%"
                            title="{n(r.low_crits)} of {n(r.crits)} crits from Low Blow"></span>
                    {/if}
                  </span>
                </span>
                <span class="bar-value">{pct(r.rate)}</span>
                <span class="bar-value dim">{n(r.attacks)}</span>
              </div>
            {/each}
          </div>
        {/if}
        {#if thinCreatures}
          <p class="thin-note">
            {thinCreatures} creature{thinCreatures === 1 ? '' : 's'} under {minAttacks} attacks not shown.
          </p>
        {/if}
      </div>

      <!-- Per spell: a crit is decided once per cast and applies to every
           creature the cast hit, so casts — not hits — are the rolls. -->
      <div class="block">
        <div class="block-head">
          <h3>Per spell</h3>
          <span class="block-sub">crit casts per cast · min {minCasts} casts</span>
        </div>
        {#if !shownSpells.length}
          <div class="state small">No spell reached {minCasts} casts — see Numbers.</div>
        {:else}
          <div class="chart" on:mouseleave={() => (hovered = null)} role="list">
            <div class="chart-heads" aria-hidden="true">
              <span></span><span class="col-head">Crit rate</span><span></span>
              <span class="col-head num">casts</span>
            </div>
            {#each shownSpells as r (r.source)}
              <div class="bar-row" role="listitem"
                   on:mousemove={(e) => onRowMove(e, spellTip(r))}>
                <span class="bar-label" title="{r.source}{r.words ? ` — ${r.words}` : ''}">{r.source}</span>
                <span class="bar-track">
                  {#if avgCast !== null}
                    <span class="avg-tick" style="left:{width(avgCast, spellMax)}"
                          title="hunt average {pct(avgCast)}"></span>
                  {/if}
                  <span class="bar-fill" class:hot={hovered?.title === r.source}
                        style="width:{width(r.rate, spellMax)}"
                        aria-label="{r.source}: {pct(r.rate)} of {n(r.casts)} casts">
                    {#if r.low_only}
                      <span class="bar-low" style="width:{lowShare(r.low_only, r.crits)}%"
                            title="{n(r.low_only)} of {n(r.crits)} crit casts were Low Blow's alone"></span>
                    {/if}
                  </span>
                </span>
                <span class="bar-value">{pct(r.rate)}</span>
                <span class="bar-value dim">{n(r.casts)}</span>
              </div>
            {/each}
          </div>
        {/if}
        {#if thinSpells}
          <p class="thin-note">
            {thinSpells} spell{thinSpells === 1 ? '' : 's'} under {minCasts} casts not shown.
          </p>
        {/if}
      </div>
    </div>
  {/if}

  {#if !loading && !error && !asTable && (creatures.length || spells.length)}
    <div class="legend">
      <span class="key dot-base">Base crit</span>
      {#if hasLow && withCharms}<span class="key dot-low">Low Blow</span>{/if}
      <span class="key tick-key">Hunt average</span>
    </div>
  {/if}
</div>

{#if hovered && !asTable}
  <div class="tip" style="left:{tipX}px; top:{tipY}px">
    <strong>{hovered.title}</strong>
    <span class="tip-words">{hovered.sub}</span>
    <dl>
      <dt>Crit rate</dt><dd>{pct(hovered.rate, 2)}</dd>
      <dt>Crits</dt><dd>{n(hovered.crits)}</dd>
      <dt>Rolls</dt><dd>{n(hovered.rolls)} <span class="tip-dim">({hovered.unit})</span></dd>
      {#if hovered.low}
        <dt>{hovered.lowLabel}</dt><dd>{n(hovered.low)}</dd>
      {/if}
    </dl>
  </div>
{/if}

<style>
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }
  .crit-card { max-width: 900px; }
  .crit-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.9rem;
  }
  .head-right { display: flex; align-items: center; gap: 0.7rem; }
  .avg-note {
    font-family: var(--mono, monospace); font-size: 0.7rem; color: var(--text3);
    font-variant-numeric: tabular-nums;
  }
  .toggle { display: flex; align-items: center; gap: 0.35rem; font-size: 0.72rem; color: var(--text2); cursor: pointer; }
  .toggle input { margin: 0; accent-color: var(--amber); cursor: pointer; }
  h2 { font-size: 0.95rem; margin: 0; font-weight: 600; }
  .btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); cursor: pointer; font-size: 0.8rem; padding: 0.35rem 0.75rem;
  }
  .btn:hover { border-color: var(--text3); }
  .btn.ghost { background: transparent; color: var(--text2); }
  .btn.small { font-size: 0.72rem; padding: 0.25rem 0.55rem; }

  .state { padding: 2rem 0; text-align: center; color: var(--text2); font-family: var(--mono, monospace); font-size: 0.8rem; }
  .state.small { padding: 1rem 0; font-size: 0.72rem; }
  .state.err { color: var(--red); }

  /* ── Bars ─────────────────────────────────────────────────────────────────
     Two charts, one card, but each on its own grid: they measure different
     rolls (hits vs casts), so they get their own scale and their own average
     mark rather than sharing an axis. */
  .charts-wrap { display: flex; flex-direction: column; gap: 1.1rem; overflow-x: auto; }
  .block-head { display: flex; align-items: baseline; gap: 0.5rem; margin-bottom: 0.5rem; }
  h3 { font-size: 0.8rem; margin: 0; font-weight: 600; color: var(--text); }
  .block-sub { font-size: 0.68rem; color: var(--text3); font-family: var(--mono, monospace); }
  .chart { display: flex; flex-direction: column; gap: 6px; min-width: 420px; }
  .chart-heads, .bar-row {
    display: grid;
    grid-template-columns: minmax(96px, 148px) 1fr 52px 48px;
    align-items: center; gap: 0.6rem;
  }
  .chart-heads { margin-bottom: 0.15rem; }
  .col-head {
    font-size: 0.62rem; color: var(--text3); text-transform: uppercase;
    letter-spacing: 0.06em; font-weight: 600;
  }
  .col-head.num { text-align: right; }
  .bar-label {
    font-size: 0.76rem; color: var(--text2); text-align: right;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .bar-track { position: relative; display: block; height: 14px; }
  .bar-fill {
    position: relative; display: block; height: 100%; min-width: 2px;
    background: var(--blue); border-radius: 0 4px 4px 0;
    transition: width 140ms ease-out;
  }
  .bar-fill.hot { background: #60a5fa; }
  /* Low Blow's share of the crits, split off the base roll's at the bar's end.
     The surface-coloured border is the 2px gap between the two segments. */
  .bar-low {
    position: absolute; right: 0; top: 0; bottom: 0;
    background: var(--amber); border-left: 2px solid var(--surface);
    border-radius: 0 4px 4px 0;
  }
  .bar-fill.hot .bar-low { background: #fbbf24; }
  /* Reference mark: what this player crit across the whole hunt. */
  .avg-tick {
    position: absolute; top: -2px; bottom: -2px; width: 1px;
    background: var(--border2);
  }
  .bar-value {
    font-family: var(--mono, monospace); font-size: 0.72rem; color: var(--text2);
    font-variant-numeric: tabular-nums; text-align: right;
  }
  .bar-value.dim { color: var(--text3); font-size: 0.68rem; }
  .bar-row:hover .bar-label, .bar-row:hover .bar-value { color: var(--text); }
  .thin-note, .tbl-note {
    font-size: 0.68rem; color: var(--text3); margin: 0.5rem 0 0;
    font-family: var(--mono, monospace);
  }

  /* ── Legend ───────────────────────────────────────────────────────────── */
  .legend {
    display: flex; flex-wrap: wrap; gap: 0.9rem;
    margin-top: 0.9rem; padding-top: 0.6rem; border-top: 1px solid var(--border);
  }
  .key { font-size: 0.7rem; color: var(--text3); }
  .key::before {
    content: ''; display: inline-block; width: 7px; height: 7px; border-radius: 2px;
    margin-right: 0.35rem; vertical-align: middle;
  }
  .dot-base::before { background: var(--blue); }
  .dot-low::before { background: var(--amber); }
  .tick-key::before { width: 1px; height: 11px; border-radius: 0; background: var(--border2); }

  /* ── Table view ───────────────────────────────────────────────────────── */
  .table-wrap { overflow-x: auto; display: flex; flex-direction: column; gap: 1rem; }
  .crit-table { width: 100%; border-collapse: collapse; font-family: var(--mono, monospace); font-size: 0.72rem; }
  .crit-table th, .crit-table td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  .crit-table th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  .crit-table td { color: var(--text2); }
  .crit-table td.dim { color: var(--text3); }
  .crit-table .num { text-align: right; font-variant-numeric: tabular-nums; }
  .crit-table tr.thin td { color: var(--text3); }
  .flag { color: var(--amber); margin-left: 0.2rem; }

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
