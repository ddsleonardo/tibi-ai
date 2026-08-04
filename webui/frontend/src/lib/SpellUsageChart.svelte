<script lang="ts">
  import { api, type SpellUsageData, type SpellUsageRow } from './api'

  export let name: string
  export let player: string | null = null

  // ── Metric ──────────────────────────────────────────────────────────────────
  // A "cast" is one damage event: all hits sharing a frame come from the same
  // source, so casts count how often the spell/rune was used, while hits count
  // the creatures it landed on. Damage is the raw total those hits added up to.
  type Metric = 'casts' | 'hits' | 'damage'
  const METRICS: { key: Metric; label: string }[] = [
    { key: 'casts',  label: 'Casts' },
    { key: 'hits',   label: 'Hits' },
    { key: 'damage', label: 'Damage' },
  ]
  let metric: Metric = 'casts'
  let asTable = false

  let data: SpellUsageData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''

  async function load(video: string, who: string | null) {
    loading = true
    error = ''
    try {
      const r = await api.spellUsage(video, who ?? undefined)
      data = r
      if (!r.ready) error = r.reason ?? 'No spell-usage data.'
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

  $: rows = [...(data?.rows ?? [])].sort((a, b) => b[metric] - a[metric])
  $: max = rows.length ? rows[0][metric] : 0
  $: unknown = data?.unknown ?? { casts: 0, hits: 0, damage: 0 }
  $: reflection = data?.reflection ?? { casts: 0, hits: 0, damage: 0 }
  $: totals = data?.totals ?? { casts: 0, hits: 0, damage: 0 }

  // ── Tooltip ─────────────────────────────────────────────────────────────────
  let hovered: SpellUsageRow | null = null
  let tipX = 0
  let tipY = 0

  function onRowMove(e: MouseEvent, r: SpellUsageRow) {
    hovered = r
    tipX = Math.min(e.clientX + 14, window.innerWidth - 240)
    tipY = Math.max(e.clientY - 12, 8)
  }

  // ── Formatting ──────────────────────────────────────────────────────────────
  const n = (x: number) => x.toLocaleString()

  function compact(x: number): string {
    if (x >= 1_000_000) return `${(x / 1_000_000).toFixed(x >= 10_000_000 ? 1 : 2)}M`
    if (x >= 10_000) return `${(x / 1000).toFixed(0)}k`
    return n(x)
  }

  // Damage runs to seven digits; casts and hits stay readable in full.
  const label = (x: number, m: Metric) => (m === 'damage' ? compact(x) : n(x))
  const pct = (x: number, of: number) => (of > 0 ? `${((x / of) * 100).toFixed(1)}%` : '—')
  const per = (x: number, casts: number) => (casts > 0 ? (x / casts).toFixed(1) : '—')
</script>

<div class="card usage-card">
  <div class="usage-head">
    <div>
      <h2>Spell usage</h2>
      <p class="sub">
        Damage events by source{player ? ` · ${player}` : ''} — reflection and
        unattributed events excluded
      </p>
    </div>
    <div class="head-tools">
      <div class="seg" role="group" aria-label="Metric">
        {#each METRICS as m}
          <button class="seg-btn" class:active={metric === m.key}
                  aria-pressed={metric === m.key}
                  on:click={() => (metric = m.key)}>{m.label}</button>
        {/each}
      </div>
      <button class="btn ghost small" on:click={() => (asTable = !asTable)}>
        {asTable ? 'Chart' : 'Numbers'}
      </button>
    </div>
  </div>

  {#if loading}
    <div class="state">Loading spell usage…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !rows.length}
    <div class="state">No damage event has an attributed source.</div>
  {:else if asTable}
    <table class="usage-table">
      <thead>
        <tr>
          <th>source</th><th>incantation</th>
          <th class="num">casts</th><th class="num">hits</th>
          <th class="num">hits/cast</th><th class="num">damage</th>
          <th class="num">dmg/cast</th>
        </tr>
      </thead>
      <tbody>
        {#each rows as r (r.source)}
          <tr>
            <td>{r.source}</td>
            <td class="words">{r.words ?? '—'}</td>
            <td class="num">{n(r.casts)}</td>
            <td class="num">{n(r.hits)}</td>
            <td class="num">{per(r.hits, r.casts)}</td>
            <td class="num">{n(r.damage)}</td>
            <td class="num">{per(r.damage, r.casts)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  {:else}
    <div class="bars" on:mouseleave={() => (hovered = null)} role="list">
      {#each rows as r (r.source)}
        <div class="bar-row" role="listitem"
             on:mousemove={(e) => onRowMove(e, r)}>
          <span class="bar-label" title={r.words ?? r.source}>{r.source}</span>
          <span class="bar-track">
            <span class="bar-fill" class:hot={hovered?.source === r.source}
                  style="width:{max > 0 ? (r[metric] / max) * 100 : 0}%"
                  aria-label="{r.source}: {n(r[metric])} {metric}"></span>
          </span>
          <span class="bar-value">{label(r[metric], metric)}</span>
        </div>
      {/each}
    </div>
  {/if}

  {#if !loading && !error}
    <div class="notes">
      <p class="note">
        <span class="note-key">Unknown source</span>
        {n(unknown.casts)} of {n(totals.casts)} events ({pct(unknown.casts, totals.casts)})
        · {n(unknown.hits)} hits · {n(unknown.damage)} damage ({pct(unknown.damage, totals.damage)})
      </p>
      {#if reflection.casts}
        <p class="note">
          <span class="note-key">Damage reflection</span>
          {n(reflection.casts)} of {n(totals.casts)} events ({pct(reflection.casts, totals.casts)})
          · {n(reflection.hits)} hits · {n(reflection.damage)} damage ({pct(reflection.damage, totals.damage)})
        </p>
      {/if}
      <p class="note-foot">
        {#if reflection.casts}
          Neither is plotted above — reflection is a passive proc, not a cast,
          and it fires often enough to flatten every real spell into a sliver.
        {:else}
          Not plotted above.
        {/if}
      </p>
    </div>
  {/if}
</div>

{#if hovered && !asTable}
  <div class="tip" style="left:{tipX}px; top:{tipY}px">
    <strong>{hovered.source}</strong>
    {#if hovered.words}<span class="tip-words">{hovered.words}</span>{/if}
    <dl>
      <dt>Casts</dt><dd>{n(hovered.casts)} <span class="tip-dim">({pct(hovered.casts, totals.casts)} of all events)</span></dd>
      <dt>Hits</dt><dd>{n(hovered.hits)} <span class="tip-dim">({per(hovered.hits, hovered.casts)} per cast)</span></dd>
      <dt>Damage</dt><dd>{n(hovered.damage)} <span class="tip-dim">({per(hovered.damage, hovered.casts)} per cast)</span></dd>
    </dl>
  </div>
{/if}

<style>
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }
  .usage-card { max-width: 900px; }
  .usage-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.9rem;
  }
  h2 { font-size: 0.95rem; margin: 0 0 0.2rem; font-weight: 600; }
  .sub { margin: 0; font-size: 0.74rem; color: var(--text3); }
  .head-tools { display: flex; align-items: center; gap: 0.5rem; }

  .seg { display: inline-flex; border: 1px solid var(--border2); border-radius: 6px; overflow: hidden; }
  .seg-btn {
    background: var(--surface2); border: none; color: var(--text2); cursor: pointer;
    font-size: 0.74rem; padding: 0.3rem 0.7rem;
  }
  .seg-btn + .seg-btn { border-left: 1px solid var(--border2); }
  .seg-btn:hover { color: var(--text); }
  .seg-btn.active { background: var(--blue); color: #fff; }
  .btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); cursor: pointer; font-size: 0.8rem; padding: 0.35rem 0.75rem;
  }
  .btn:hover { border-color: var(--text3); }
  .btn.ghost { background: transparent; color: var(--text2); }
  .btn.small { font-size: 0.72rem; padding: 0.25rem 0.55rem; }

  .state { padding: 2rem 0; text-align: center; color: var(--text2); font-family: var(--mono, monospace); font-size: 0.8rem; }
  .state.err { color: var(--red); }

  /* ── Bars ─────────────────────────────────────────────────────────────── */
  .bars { display: flex; flex-direction: column; gap: 6px; }
  .bar-row {
    display: grid; grid-template-columns: minmax(96px, 168px) 1fr 62px;
    align-items: center; gap: 0.6rem;
  }
  .bar-label {
    font-size: 0.76rem; color: var(--text2); text-align: right;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  /* The track is the full-width slot; the fill is the mark — 14px thin, square
     at the baseline and 4px-rounded at the data end. */
  .bar-track { display: block; height: 14px; }
  .bar-fill {
    display: block; height: 100%; min-width: 2px;
    background: var(--blue); border-radius: 0 4px 4px 0;
    transition: width 140ms ease-out;
  }
  .bar-fill.hot { background: #60a5fa; }
  .bar-value {
    font-family: var(--mono, monospace); font-size: 0.72rem; color: var(--text2);
    font-variant-numeric: tabular-nums; text-align: right;
  }
  .bar-row:hover .bar-label, .bar-row:hover .bar-value { color: var(--text); }

  .notes { margin-top: 1rem; padding-top: 0.7rem; border-top: 1px solid var(--border); }
  .note {
    margin: 0 0 0.2rem;
    font-size: 0.74rem; color: var(--text3); font-variant-numeric: tabular-nums;
  }
  .note-key { color: var(--text2); font-weight: 600; margin-right: 0.35rem; }
  .note-foot { margin: 0.4rem 0 0; font-size: 0.72rem; color: var(--text3); font-style: italic; }

  /* ── Table view ───────────────────────────────────────────────────────── */
  .usage-table { width: 100%; border-collapse: collapse; font-family: var(--mono, monospace); font-size: 0.72rem; }
  .usage-table th, .usage-table td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  .usage-table th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  .usage-table td { color: var(--text2); }
  .usage-table td.words { color: var(--text3); }
  .usage-table .num { text-align: right; font-variant-numeric: tabular-nums; }

  /* ── Tooltip ──────────────────────────────────────────────────────────── */
  .tip {
    position: fixed; z-index: 3500; pointer-events: none;
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 8px;
    padding: 0.5rem 0.65rem; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
    font-size: 0.72rem; color: var(--text2); min-width: 190px;
  }
  .tip strong { color: var(--text); font-size: 0.78rem; }
  .tip-words { display: block; color: var(--text3); font-family: var(--mono, monospace); font-size: 0.68rem; margin-bottom: 0.3rem; }
  .tip dl { display: grid; grid-template-columns: auto 1fr; gap: 1px 0.6rem; margin: 0; }
  .tip dt { color: var(--text3); }
  .tip dd { margin: 0; color: var(--text); font-variant-numeric: tabular-nums; }
  .tip-dim { color: var(--text3); font-variant-numeric: tabular-nums; }
</style>
