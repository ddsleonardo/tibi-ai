<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type CharmPlanData, type CharmPlanRow, type CharmSettings } from './api'
  import CreatureSprite from './CreatureSprite.svelte'

  export let name: string
  export let player: string

  const GROUPS = [
    { title: 'Major', charms: ['low blow', 'savage blow', 'overpower', 'overflux', 'carnage', 'parry', 'dodge',
                               'zap', 'freeze', 'enflame', 'poison', 'curse', 'divine wrath', 'wound'] },
    { title: 'Minor', charms: ['vampiric embrace', "void's call", 'void inversion', 'gut'] },
  ]
  const STATS = [
    { key: 'level', label: 'Level' },
    { key: 'max_hp', label: 'Max HP' },
    { key: 'max_mana', label: 'Max mana' },
  ] as const

  let settings: CharmSettings | null = null
  let plan: CharmPlanData | null = null
  let error = ''
  let editing = false
  let asTable = false

  const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

  onMount(async () => {
    try {
      settings = await api.charms(player)
      editing = !Object.keys(settings.tiers).length
      plan = await api.charmPlan(name, player)
    } catch (e) {
      error = message(e)
    }
  })

  // One save at a time, so quick clicks cannot land out of order.
  let saving = Promise.resolve()
  function save() {
    const body = settings!
    saving = saving.then(async () => {
      if (body !== settings) return   // a newer change is queued behind this one
      try {
        await api.putCharms(player, body)
        plan = await api.charmPlan(name, player)
        error = ''
      } catch (e) {
        error = message(e)
      }
    })
  }

  function setTier(charm: string, tier: number) {
    const { [charm]: old, ...rest } = settings!.tiers
    settings = { ...settings!, tiers: old === tier ? rest : { ...rest, [charm]: tier } }
    save()
  }

  function setStat(key: 'level' | 'max_hp' | 'max_mana', text: string) {
    const v = parseInt(text, 10)
    settings = { ...settings!, [key]: v > 0 ? v : null }
    save()
  }

  $: rows = plan?.rows ?? []
  $: placed = rows.filter((r) => r.creature)
  $: spare = rows.filter((r) => !r.creature)
  $: creatures = plan?.creatures ?? []
  $: byCreature = creatures
    .map((c) => ({ ...c, charms: placed.filter((r) => r.creature === c.name) }))
    .filter((c) => c.charms.length)
  $: gain = placed.filter((r) => r.unit === 'damage').reduce((t, r) => t + (r.value ?? 0), 0)

  const title = (s: string) => s.replace(/(^| )[a-z]/g, (c) => c.toUpperCase())
  function compact(x: number): string {
    if (x >= 1_000_000) return `${(x / 1_000_000).toFixed(2)}M`
    if (x >= 10_000) return `${(x / 1000).toFixed(0)}k`
    return Math.round(x).toLocaleString()
  }

  /** Where the charm was during the hunt, when that is not where it should be. */
  function before(r: CharmPlanRow): string {
    const elsewhere = r.used_on.filter((c) => c !== r.creature)
    if (elsewhere.length) return `was on ${elsewhere.map((c) => c in r.values ? `${c} (${compact(r.values[c])})` : c).join(', ')}`
    return r.used_on.length ? 'already there' : ''
  }

  function whyNot(r: CharmPlanRow): string {
    if (Object.keys(r.values).length) {
      return Object.values(r.values).some((v) => v > 0) ? 'no creature left' : 'nothing to gain here'
    }
    if (r.charm === 'overpower' && !settings?.max_hp) return 'needs your max HP'
    if (r.charm === 'overflux' && !settings?.max_mana) return 'needs your max mana'
    return 'creature stats unknown'
  }
</script>

<div class="card">
  <div class="head">
    <h2>Charm planner</h2>
    <div class="tools">
      {#if rows.length}
        <button class="btn" on:click={() => (asTable = !asTable)}>{asTable ? 'Plan' : 'Numbers'}</button>
      {/if}
      <button class="btn" aria-expanded={editing} on:click={() => (editing = !editing)}>My charms</button>
    </div>
  </div>

  {#if error}<div class="state err">{error}</div>{/if}

  {#if settings && editing}
    <div class="setup">
      {#each GROUPS as g (g.title)}
        <div class="group">
          <h3>{g.title}</h3>
          <div class="charms">
            {#each g.charms as c (c)}
              <div class="charm" class:on={settings.tiers[c]} role="group" aria-label="{title(c)} tier">
                <span>{title(c)}</span>
                {#each [1, 2, 3] as t}
                  <button aria-pressed={settings.tiers[c] === t} on:click={() => setTier(c, t)}
                          title={settings.tiers[c] === t ? 'Remove' : `Unlocked at tier ${t}`}>{t}</button>
                {/each}
              </div>
            {/each}
          </div>
        </div>
      {/each}
      <div class="stats">
        {#each STATS as s (s.key)}
          <label>{s.label}
            <input type="number" min="1" value={settings[s.key] ?? ''}
                   on:change={(e) => setStat(s.key, e.currentTarget.value)} />
          </label>
        {/each}
      </div>
    </div>
  {/if}

  {#if !plan}
    {#if !error}<div class="state">Loading charm plan…</div>{/if}
  {:else if !plan.ready}
    <div class="state err">{plan.reason ?? 'No data.'}</div>
  {:else if !creatures.length}
    <div class="state">Too few attacks in this hunt to plan for.</div>
  {:else if !rows.length}
    <div class="state">Pick the charms you have unlocked.</div>
  {:else if asTable}
    <div class="scroll">
      <table>
        <thead>
          <tr><th>charm</th>{#each creatures as c (c.name)}<th class="num">{c.name}</th>{/each}<th>unit</th></tr>
        </thead>
        <tbody>
          {#each rows as r (r.charm)}
            <tr>
              <td>{title(r.charm)} {r.tier}</td>
              {#each creatures as c (c.name)}
                <td class="num" class:pick={r.creature === c.name}>{c.name in r.values ? compact(r.values[c.name]) : '—'}</td>
              {/each}
              <td class="dim">{r.unit}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <ul class="plan">
      {#each byCreature as c (c.name)}
        <li>
          <CreatureSprite name={c.name} size={36} />
          <span class="creature">{c.name}</span>
          <div class="picks">
            {#each c.charms as r (r.charm)}
              <div class="pick-row">
                <strong class:minor={r.kind === 'minor'}>{title(r.charm)}</strong>
                <span class="value">+{compact(r.value ?? 0)} {r.unit}</span>
                <span class="dim">{before(r)}</span>
              </div>
            {/each}
          </div>
        </li>
      {/each}
    </ul>
    {#if gain > 0}
      <p class="note">Together about +{compact(gain)} damage over this hunt, next to the {compact(plan.damage)} you dealt.</p>
    {/if}
    {#if spare.length}
      <p class="note">Not placed: {spare.map((r) => `${title(r.charm)} (${whyNot(r)})`).join(', ')}.</p>
    {/if}
  {/if}

  {#if rows.length && creatures.length}
    <p class="note fine">
      Estimates from this hunt's attacks, crits and kills. Parry reads low, because it reflects damage before your
      protections. Carnage counts one neighbour per trigger. Leech ignores any area-spell reduction.
    </p>
  {/if}
</div>

<style>
  .card { max-width: 900px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1rem 1.1rem 1.15rem; }
  .head { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: 0.9rem; }
  .tools { display: flex; gap: 0.4rem; }
  h2 { font-size: 0.95rem; margin: 0; font-weight: 600; }
  h3 { font-size: 0.75rem; margin: 0 0 0.4rem; font-weight: 600; color: var(--text2); }
  .btn { background: transparent; border: 1px solid var(--border2); border-radius: 6px; color: var(--text2); cursor: pointer; font-size: 0.72rem; padding: 0.25rem 0.55rem; }
  .btn:hover { border-color: var(--text3); }
  .btn[aria-expanded='true'] { color: var(--text); background: var(--surface2); }
  .state { padding: 1.5rem 0; text-align: center; color: var(--text2); font-size: 0.8rem; }
  .state.err { color: var(--red); }

  .setup { display: grid; gap: 0.9rem; padding-bottom: 1rem; margin-bottom: 0.9rem; border-bottom: 1px solid var(--border); }
  .charms { display: grid; grid-template-columns: repeat(auto-fill, minmax(195px, 1fr)); gap: 0.35rem 1.2rem; }
  .charm { display: flex; align-items: center; gap: 3px; font-size: 0.8rem; color: var(--text3); }
  .charm.on { color: var(--text); }
  .charm span { flex: 1; }
  .charm button { width: 1.6rem; height: 1.5rem; border: 1px solid var(--border2); border-radius: 4px; background: var(--surface2); color: var(--text2); font-size: 0.72rem; cursor: pointer; }
  .charm button:hover { border-color: var(--text3); }
  .charm button[aria-pressed='true'] { background: var(--gold); border-color: var(--gold); color: var(--on-gold); font-weight: 600; }
  .stats { display: flex; flex-wrap: wrap; gap: 0.6rem 1.2rem; }
  .stats label { display: flex; align-items: center; gap: 0.5rem; font-size: 0.8rem; color: var(--text2); }
  .stats input { width: 6rem; background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px; color: var(--text); font-size: 0.8rem; padding: 0.25rem 0.45rem; }

  .plan { list-style: none; margin: 0; padding: 0; }
  .plan li { display: grid; grid-template-columns: 36px minmax(110px, 190px) 1fr; gap: 0.8rem; align-items: center; padding: 0.5rem 0; border-bottom: 1px solid var(--border); font-size: 0.85rem; }
  .creature { font-weight: 550; }
  .picks { display: grid; gap: 0.15rem; }
  .pick-row { display: flex; flex-wrap: wrap; gap: 0 0.8rem; align-items: baseline; }
  .pick-row strong { color: var(--gold); font-weight: 600; min-width: 8.5rem; }
  .pick-row strong.minor { color: var(--text2); }
  .value { font-variant-numeric: tabular-nums; }
  .dim { color: var(--text3); font-size: 0.76rem; }
  .note { margin: 0.7rem 0 0; font-size: 0.8rem; color: var(--text2); }
  .note.fine { font-size: 0.74rem; color: var(--text3); max-width: 75ch; }

  .scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.76rem; }
  th, td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  th { color: var(--text3); font-weight: 600; }
  td { color: var(--text2); }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  td.pick { color: var(--gold); font-weight: 650; }
  @media (max-width: 600px) { .plan li { grid-template-columns: 36px 1fr; } .picks { grid-column: 2; } }
</style>
