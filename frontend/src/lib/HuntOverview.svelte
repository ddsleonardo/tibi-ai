<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type HuntPreset, type HuntSummary, type LootSummaryData, type VideoRecord } from './api'
  import CreatureSprite from './CreatureSprite.svelte'
  import HuntEquipment from './HuntEquipment.svelte'
  import HuntWeapon from './HuntWeapon.svelte'
  import { clock, compact, dateLabel, videoTitle } from './videoInfo'

  export let video: VideoRecord
  export let summary: HuntSummary

  const TOP = 8
  const n = (v: number) => Math.round(v).toLocaleString('en')

  let loot: LootSummaryData | null = null
  let allCreatures = false
  let presets: HuntPreset[] | null = null   // null until loaded, so nothing is overwritten blindly
  let adding = false
  let addError = ''

  onMount(async () => {
    api.huntPresets().then((p) => (presets = p)).catch(() => {})
    loot = await api.lootSummary(video.name).catch(() => null)   // the hunt may have no loot step yet
  })

  // The Hunt Planner weighs creatures by kills. The date keeps hunts in one place apart.
  $: killed     = summary.creatures.filter((c) => c.kills > 0).sort((a, b) => b.kills - a.kills)
  $: presetName = [...new Set([videoTitle(video), dateLabel(video.name)])].filter(Boolean).join(' · ')
  $: inPlanner  = !!presets?.some((p) => p.name.toLowerCase() === presetName.toLowerCase())

  async function addToPlanner() {
    adding = true
    addError = ''
    try {
      presets = await api.saveHuntPreset({
        name: presetName,
        hunting_place: video.dungeon || null,
        creatures: killed.map((c) => ({ name: c.name, count: c.kills })),
      })
    } catch (e: unknown) {
      addError = String(e)
    } finally {
      adding = false
    }
  }

  $: seconds   = summary.duration_s
  $: creatures = allCreatures ? summary.creatures : summary.creatures.slice(0, TOP)
  $: topDamage = summary.creatures[0]?.damage || 1
  // A misread name or a passer-by lands a hit or two; they are not the party.
  $: players   = summary.players.filter((p) => p.damage >= summary.damage * 0.01)

  $: lootRows  = loot?.ready ? loot.rows : []
  $: lootValue = lootRows.reduce((t, r) => t + r.value_total, 0)
  $: items = (() => {
    const acc = new Map<string, { item: string; total: number; value: number }>()
    for (const it of lootRows.flatMap((r) => r.items)) {
      const sum = acc.get(it.item) ?? { item: it.item, total: 0, value: 0 }
      sum.total += it.total
      sum.value += it.value_total
      acc.set(it.item, sum)
    }
    return [...acc.values()].filter((i) => i.value > 0).sort((a, b) => b.value - a.value).slice(0, TOP)
  })()

  $: tiles = [
    { label: 'Damage', value: compact(summary.damage), full: n(summary.damage) },
    ...(seconds ? [{ label: 'Damage per second', value: n(summary.damage / seconds), full: '' }] : []),
    { label: 'Kills', value: n(summary.kills), full: '' },
    ...(lootRows.length ? [{ label: 'Loot value', value: `${compact(lootValue)} gp`, full: `${n(lootValue)} gp` }] : []),
    ...(seconds ? [{ label: 'Hunt time', value: clock(seconds), full: `${summary.t_start} to ${summary.t_end}` }] : []),
  ]
</script>

<div class="tiles">
  {#each tiles as t (t.label)}
    <div class="tile" title={t.full || undefined}>
      <span class="label">{t.label}</span>
      <span class="value">{t.value}</span>
    </div>
  {/each}
</div>

<div class="columns">
  <div class="side">
    <section>
      <div class="head">
        <h2>Creatures</h2>
        {#if inPlanner}
          <a class="more" href="#/hunt/{encodeURIComponent(presetName)}">Open in Hunt Planner</a>
        {:else if presets && killed.length}
          <button class="more" on:click={addToPlanner} disabled={adding}
            title="Save these creatures as a preset, weighted by kills">{adding ? 'Adding…' : 'Add to Hunt Planner'}</button>
        {/if}
      </div>
      {#if addError}<p class="error" role="alert">{addError}</p>{/if}
      <table>
        <thead><tr><th colspan="2">Creature</th><th class="num">Damage taken</th><th class="num">Kills</th></tr></thead>
        <tbody>
          {#each creatures as c (c.name)}
            <tr title="{c.name}: {n(c.damage)} damage, {n(c.kills)} kills">
              <td class="pic"><CreatureSprite name={c.name} size={36} /></td>
              <td class="bar-cell">
                <span>{c.name}</span>
                <span class="track"><i style="width:{(100 * c.damage) / topDamage}%"></i></span>
              </td>
              <td class="num">{compact(c.damage)}</td>
              <td class="num">{n(c.kills)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
      {#if summary.creatures.length > TOP}
        <button class="more" on:click={() => (allCreatures = !allCreatures)}>
          {allCreatures ? 'Show fewer' : `Show all ${summary.creatures.length}`}
        </button>
      {/if}
    </section>

    <HuntEquipment name={video.name} />
  </div>

  <div class="side">
    <section>
      <h2>Party</h2>
      <table>
        <thead>
          <tr><th>Player</th><th class="num">Share</th>{#if seconds}<th class="num">Per second</th>{/if}<th class="num">Kills</th></tr>
        </thead>
        <tbody>
          {#each players as p (p.name)}
            {@const share = (100 * p.damage) / (summary.damage || 1)}
            <tr title="{p.name}: {n(p.damage)} damage">
              <td class="bar-cell">
                <span>{p.name}</span>
                <span class="track"><i style="width:{share}%"></i></span>
              </td>
              <td class="num">{share.toFixed(0)}%</td>
              {#if seconds}<td class="num">{n(p.damage / seconds)}</td>{/if}
              <td class="num">{n(p.kills)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </section>

    <HuntWeapon name={video.name} />

    {#if items.length}
      <section>
        <h2>Most valuable loot</h2>
        <table>
          <thead><tr><th>Item</th><th class="num">Amount</th><th class="num">Value</th></tr></thead>
          <tbody>
            {#each items as i (i.item)}
              <tr title="{n(i.value)} gp">
                <td class="item">{i.item}</td>
                <td class="num">{n(i.total)}</td>
                <td class="num">{compact(i.value)} gp</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </section>
    {/if}
  </div>
</div>

<style>
  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: 1px; background: var(--border); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
  .tile { background: var(--surface); padding: 0.9rem 1.1rem; display: flex; flex-direction: column; }
  .label { font-size: 0.8rem; color: var(--text2); }
  .value { font-size: 1.65rem; font-weight: 650; letter-spacing: -0.01em; line-height: 1.25; }

  .columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1.1rem; margin-top: 1.1rem; align-items: start; }
  .side { display: grid; gap: 1.1rem; }
  section { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.1rem; min-width: 0; }
  h2 { margin: 0 0 0.5rem; font-size: 1rem; font-weight: 650; }

  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  th { text-align: left; font-size: 0.76rem; font-weight: 500; color: var(--text3); padding: 0.2rem 0; white-space: nowrap; }
  td { padding: 0.45rem 0; border-top: 1px solid var(--border); vertical-align: middle; }
  .num { text-align: right; padding-left: 1rem; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .pic { width: 2.9rem; }
  .bar-cell { width: 60%; }
  .item::first-letter { text-transform: uppercase; }
  .item { display: table-cell; }
  .track { display: block; margin-top: 0.3rem; }
  .track i { display: block; height: 5px; min-width: 2px; border-radius: 0 3px 3px 0; background: var(--blue); }
  .head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
  .head .more { margin-top: 0; text-decoration: none; }
  .head .more:hover { text-decoration: underline; }
  .error { margin: 0 0 0.5rem; color: var(--red); font-size: 0.85rem; }
  .more { margin-top: 0.6rem; background: none; border: none; padding: 0; color: var(--gold); cursor: pointer; font-size: 0.85rem; }
  .more:hover { text-decoration: underline; }
  @media (max-width: 900px) { .columns { grid-template-columns: 1fr; } }
</style>
