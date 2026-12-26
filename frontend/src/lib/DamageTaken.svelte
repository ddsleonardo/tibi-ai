<script lang="ts">
  import { api, type DamageTakenData } from './api'
  import CreatureSprite from './CreatureSprite.svelte'
  import { loadSprites } from './sprites'

  export let name: string
  export let player: string

  let data: DamageTakenData | null = null
  let error = ''
  let mode: 'split' | 'grouped' = 'split'

  const n = (v: number) => Math.round(v).toLocaleString('en')

  async function load(video: string, who: string) {
    data = null
    error = ''
    try {
      const r = await api.damageTaken(video, who)
      if (video !== name || who !== player) return   // another tab was opened meanwhile
      data = r
      if (!r.ready) error = r.reason ?? 'No damage-taken data.'
      loadSprites(r.rows.flatMap((x) => x.creature ?? []))
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    }
  }
  $: load(name, player)

  $: rows  = data?.rows ?? []
  $: total = rows.reduce((t, r) => t + r.total, 0)
  $: top   = Math.max(1, ...rows.map((r) => r.total))
</script>

<div class="card">
  <div class="head">
    <div>
      <h2>Damage taken</h2>
      {#if total}
        <p>{n(total)} in all{data?.duration_s ? `, ${n(total / data.duration_s)} per second` : ''}</p>
      {/if}
    </div>
    <div class="modes" role="group" aria-label="Hits on consecutive log lines">
      <button aria-pressed={mode === 'split'} class:active={mode === 'split'} on:click={() => (mode = 'split')}
              title="Count every hit in the log">Each hit</button>
      <button aria-pressed={mode === 'grouped'} class:active={mode === 'grouped'} on:click={() => (mode = 'grouped')}
              title="Add up hits by the same kind of creature when nothing else comes between them in the log">Consecutive together</button>
    </div>
  </div>

  {#if error}
    <div class="state err">{error}</div>
  {:else if !data}
    <div class="state">Loading damage taken…</div>
  {:else if !rows.length}
    <div class="state">No damage taken recorded for this player.</div>
  {:else}
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th colspan="2">Creature</th><th class="num">Total</th><th class="num">Share</th>
            <th class="num">{mode === 'split' ? 'Hits' : 'Moments'}</th><th class="num">Average</th><th class="num">Biggest</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as r (r.creature)}
            <tr>
              <td class="pic">{#if r.creature}<CreatureSprite name={r.creature} size={30} />{/if}</td>
              <td class="who">
                {#if r.creature}<span>{r.creature}</span>
                {:else}<span class="dim" title="The log only says “You lose 5 hitpoints”, which is mostly poison and burning">No attacker named</span>{/if}
                <span class="track"><i style="width:{(100 * r.total) / top}%"></i></span>
              </td>
              <td class="num strong">{n(r.total)}</td>
              <td class="num">{((100 * r.total) / total).toFixed(1)}%</td>
              <td class="num">{n(r[mode].hits)}</td>
              <td class="num">{n(r[mode].avg)}</td>
              <td class="num">{n(r[mode].max)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</div>

<style>
  .card { max-width: 900px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1rem 1.1rem 1.15rem; }
  .head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 0.6rem 1rem; margin-bottom: 0.7rem; }
  h2 { margin: 0; font-size: 0.95rem; font-weight: 600; }
  .head p { margin: 0.2rem 0 0; font-size: 0.78rem; color: var(--text3); }

  .modes { display: inline-flex; border: 1px solid var(--border2); border-radius: 6px; overflow: hidden; }
  .modes button { padding: 0.3rem 0.7rem; border: none; background: transparent; color: var(--text2); font-size: 0.76rem; cursor: pointer; }
  .modes button + button { border-left: 1px solid var(--border2); }
  .modes button:hover { color: var(--text); }
  .modes button.active { background: var(--surface2); color: var(--text); font-weight: 600; }
  .modes button:focus-visible { outline-offset: -2px; }

  .scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.84rem; }
  th { padding: 0.2rem 0; text-align: left; font-size: 0.72rem; font-weight: 500; color: var(--text3); white-space: nowrap; }
  td { padding: 0.4rem 0; border-top: 1px solid var(--border); vertical-align: middle; color: var(--text2); }
  .num { padding-left: 1.1rem; text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .strong, .who { color: var(--text); }
  .pic { width: 2.6rem; }
  .who { width: 45%; min-width: 10rem; }
  .dim { color: var(--text3); }
  .track { display: block; margin-top: 0.25rem; }
  .track i { display: block; height: 5px; min-width: 2px; border-radius: 0 3px 3px 0; background: var(--blue); }

  .state { padding: 2rem 0; text-align: center; color: var(--text2); font-size: 0.8rem; }
  .state.err { color: var(--red); }
</style>
