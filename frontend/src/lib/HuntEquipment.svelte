<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type EquipmentData } from './api'
  import { clock } from './videoInfo'

  export let name: string

  const SLOTS = ['head', 'neck', 'backpack', 'armor', 'weapon', 'shield', 'legs', 'ring', 'extra', 'feet']

  let data: EquipmentData | null = null
  onMount(async () => {
    data = await api.equipment(name).catch(() => null)
  })

  $: worn = SLOTS.flatMap((slot) => (data?.slots[slot] ? [{ slot, ...data.slots[slot] }] : []))
</script>

{#if worn.length}
  <section>
    <div class="head">
      <h2>Equipment</h2>
      {#if data?.read_at_s}<span class="when">as worn at {clock(data.read_at_s)}</span>{/if}
    </div>
    <ul>
      {#each worn as w (w.slot)}
        <li>
          <img src={w.id ? `https://static.tibia.com/images/charactertrade/objects/${w.id}.gif` : w.image} alt="" width="32" height="32" />
          <span>{w.item ?? `Unknown ${w.slot} item`}</span>
          <span class="imbuements">
            {#each w.imbuements ?? [] as i}
              <span class="imbuement"><img src={i.image} alt="" width="32" height="32" />{i.name ?? 'Unknown imbuement'}</span>
            {/each}
          </span>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  section { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.1rem; min-width: 0; }
  .head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
  h2 { margin: 0 0 0.5rem; font-size: 1rem; font-weight: 650; }
  .when { font-size: 0.76rem; color: var(--text3); }
  ul { list-style: none; margin: 0; padding: 0; font-size: 0.88rem; }
  li { display: grid; grid-template-columns: 32px minmax(0, 1fr) minmax(0, 1.2fr); gap: 0.7rem; align-items: center; padding: 0.35rem 0; border-top: 1px solid var(--border); }
  .imbuements { display: grid; gap: 0.25rem; }
  .imbuement { display: flex; align-items: center; gap: 0.5rem; color: var(--text2); font-size: 0.82rem; }
  .imbuement img { border-radius: 3px; }
</style>
