<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type ProficiencyPerk, type WeaponEntry } from './api'
  import { withPerks } from './perks'

  export let name: string

  let weapon = ''
  let perks: { tier: number; perk: ProficiencyPerk }[] = []

  onMount(async () => {
    const [detection, build, weapons] = await Promise.all([
      api.proficiency(name).catch(() => null),
      api.build(name).catch(() => null),
      api.weapons().catch((): WeaponEntry[] => []),
    ])
    // Locking a build is the user vouching for it. Otherwise the video knows best.
    const read = detection?.detected && detection.weapon
      ? { weapon: detection.weapon, perks: detection.perks ?? [] } : null
    const saved = build?.weapon ? { weapon: build.weapon, perks: build.perks ?? [] } : null
    const chosen = build?.proficiency_locked ? saved ?? read : read ?? saved
    const entry = weapons.find((w) => w.name === chosen?.weapon)
    if (!chosen || !entry) return
    const { weapon: full, sel } = withPerks(entry, chosen.perks)
    perks = Object.entries(sel).map(([t, p]) => ({ tier: +t + 1, perk: full.proficiency[+t][p] }))
    weapon = chosen.weapon
  })
</script>

{#if weapon}
  <section>
    <div class="head">
      <h2>Weapon proficiency</h2>
      <a href="#/videos/{encodeURIComponent(name)}/build">Open in Build</a>
    </div>
    <p>{weapon}</p>
    <ol>
      {#each perks as { tier, perk } (tier)}
        <li value={tier}>
          <span class="tier">{tier}</span>
          <span class="icon">{#if perk.img}<img src={perk.img} alt="" />{/if}</span>
          <span>{perk.text}{#if perk.swapped}<span class="swapped" title="Not one of the perks this weapon comes with">Swapped</span>{/if}</span>
        </li>
      {/each}
    </ol>
  </section>
{/if}

<style>
  section { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.1rem; min-width: 0; }
  .head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
  h2 { margin: 0 0 0.5rem; font-size: 1rem; font-weight: 650; }
  a { color: var(--gold); font-size: 0.85rem; text-decoration: none; white-space: nowrap; }
  a:hover { text-decoration: underline; }
  p { margin: 0 0 0.5rem; font-size: 0.95rem; }
  ol { list-style: none; margin: 0; padding: 0; font-size: 0.88rem; }
  li { display: grid; grid-template-columns: 1rem 32px 1fr; gap: 0.7rem; align-items: center; padding: 0.35rem 0; border-top: 1px solid var(--border); }
  .tier { color: var(--text3); font-variant-numeric: tabular-nums; }
  .icon { height: 32px; }
  .icon img { width: 32px; height: 32px; object-fit: contain; }
  .swapped { margin-left: 0.5rem; color: var(--text3); font-size: 0.76rem; }
</style>
