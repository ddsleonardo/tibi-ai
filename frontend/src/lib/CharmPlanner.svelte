<script lang="ts">
  import { onDestroy, onMount } from 'svelte'
  import { api, type CharmPlanData, type CharmPlanRow, type CharmSettings, type HuntPresetCreature } from './api'
  import CreatureSprite from './CreatureSprite.svelte'

  /** The hunt being planned: its creatures, weighed by kills. */
  export let mix: HuntPresetCreature[]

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

  let characters: string[] | null = null
  let player = ''
  let settings: CharmSettings | null = null
  let plan: CharmPlanData | null = null
  let error = ''
  let editing = false
  let asTable = false
  let asked = 0   // only the latest plan asked for is shown; typing a count asks several

  const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

  onMount(async () => {
    try {
      characters = await api.charmCharacters()
      if (characters.length) await pick(characters[0])
    } catch (e) {
      error = message(e)
    }
  })

  async function pick(who: string) {
    player = who
    asked++   // drop an answer still on its way for someone else
    settings = plan = null
    try {
      const loaded = await api.charms(who)
      if (who !== player) return
      settings = loaded
      editing = !Object.keys(loaded.tiers).length
      error = ''
    } catch (e) {
      error = message(e)
    }
  }

  let timer: ReturnType<typeof setTimeout>
  onDestroy(() => clearTimeout(timer))
  function replan(who: string, creatures: HuntPresetCreature[]) {
    clearTimeout(timer)
    const id = ++asked
    timer = setTimeout(async () => {
      try {
        const answer = await api.charmPlan(who, creatures)
        if (id !== asked) return
        plan = answer
        error = ''
      } catch (e) {
        if (id === asked) error = message(e)
      }
    }, 250)
  }
  $: if (settings) replan(player, mix)

  // One save at a time, so quick clicks cannot land out of order.
  let saving = Promise.resolve()
  function save() {
    const who = player, body = settings!
    saving = saving.then(async () => {
      try {
        await api.putCharms(who, body)
        if (body === settings) replan(who, mix)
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
  $: sized = creatures.filter((c) => !c.recordings).map((c) => c.name)
  $: gain = placed.filter((r) => r.unit === 'damage').reduce((t, r) => t + (r.value ?? 0), 0)

  const title = (s: string) => s.replace(/(^| )[a-z]/g, (c) => c.toUpperCase())
  function compact(x: number): string {
    if (x >= 1_000_000) return `${(x / 1_000_000).toFixed(2)}M`
    if (x >= 10_000) return `${(x / 1000).toFixed(0)}k`
    return Math.round(x).toLocaleString()
  }

  function whyNot(r: CharmPlanRow): string {
    if (Object.keys(r.values).length) {
      return Object.values(r.values).some((v) => v > 0) ? 'no creature left' : 'nothing to gain here'
    }
    if (r.charm === 'overpower' && !settings?.max_hp) return 'needs your max HP'
    if (r.charm === 'overflux' && !settings?.max_mana) return 'needs your max mana'
    return 'no data on these creatures'
  }
</script>

<div class="card">
  <div class="head">
    <h2>Charm planner</h2>
    <div class="tools">
      {#if characters && characters.length > 1}
        <select aria-label="Character" value={player} on:change={(e) => pick(e.currentTarget.value)}>
          {#each characters as c (c)}<option>{c}</option>{/each}
        </select>
      {/if}
      {#if rows.length}
        <button class="btn" on:click={() => (asTable = !asTable)}>{asTable ? 'Plan' : 'Numbers'}</button>
      {/if}
      {#if settings}
        <button class="btn" aria-expanded={editing} on:click={() => (editing = !editing)}>My charms</button>
      {/if}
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

  {#if characters && !characters.length}
    <div class="state">Analyse a recording first: the planner learns how your hunts go from it.</div>
  {:else if !plan}
    {#if !error}<div class="state">Loading charm plan…</div>{/if}
  {:else if !creatures.length}
    <div class="state">No recording or HP to go by for these creatures.</div>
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
              </div>
            {/each}
          </div>
        </li>
      {/each}
    </ul>
    {#if gain > 0}
      <p class="note">Together about +{compact(gain)} damage, {(100 * gain / plan.damage).toFixed(1)}% on top of the {compact(plan.damage)} you would deal.</p>
    {/if}
    {#if spare.length}
      <p class="note">Not placed: {spare.map((r) => `${title(r.charm)} (${whyNot(r)})`).join(', ')}.</p>
    {/if}
  {/if}

  {#if plan && rows.length && creatures.length}
    <p class="note fine">
      Per {plan.per_kills.toLocaleString()} kills of this mix, from {player}'s latest recordings of each creature.
      {#if sized.length}Never recorded, so estimated from HP: {sized.join(', ')}.{/if}
      {#if plan.unknown.length}Left out, nothing to go by: {plan.unknown.join(', ')}.{/if}
      Parry reads low, because it reflects damage before your protections. Carnage counts one neighbour per trigger.
      Leech ignores any area-spell reduction.
    </p>
  {/if}
</div>

<style>
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1rem 1.1rem 1.15rem; }
  .head { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: 0.9rem; }
  .tools { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 0.4rem; }
  select { background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px; color: var(--text); font-size: 0.72rem; padding: 0.25rem 0.4rem; }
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
