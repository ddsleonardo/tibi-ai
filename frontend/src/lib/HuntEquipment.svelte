<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type EquipmentData, type WornItem } from './api'
  import { clock } from './videoInfo'

  export let name: string

  // The game's own arrangement: three columns, the middle one sitting higher.
  const COLUMNS = [
    ['neck', 'weapon', 'ring'],
    ['head', 'armor', 'legs', 'feet'],
    ['backpack', 'shield', 'extra'],
  ]
  // The names beside it go top to bottom, left to right.
  const READING_ORDER = ['head', 'neck', 'backpack', 'armor', 'weapon', 'shield', 'legs', 'ring', 'extra', 'feet']

  let data: EquipmentData | null = null
  let hovered = ''
  onMount(async () => {
    data = await api.equipment(name).catch(() => null)
  })

  $: slots = data?.slots ?? {}
  $: worn = READING_ORDER.filter((s) => slots[s])

  const label = (slot: string, w: WornItem) => w.item ?? `Unknown ${slot} item`
  const picture = (w: WornItem) =>
    w.id ? `https://static.tibia.com/images/charactertrade/objects/${w.id}.gif` : w.image
</script>

{#if worn.length}
  <section>
    <div class="head">
      <h2>Equipment</h2>
      {#if data?.read_at_s}<span class="when">as worn at {clock(data.read_at_s)}</span>{/if}
    </div>
    <div class="body">
      <div class="inventory" role="group" aria-label="Inventory">
        {#each COLUMNS as column, i}
          <div class="column" class:middle={i === 1}>
            {#each column as slot (slot)}
              {@const w = slots[slot]}
              <div class="slot" class:on={w && hovered === slot} title={w ? label(slot, w) : `No ${slot} item`}
                   role="presentation" on:mouseenter={() => (hovered = slot)} on:mouseleave={() => (hovered = '')}>
                {#if w}<img src={picture(w)} alt={label(slot, w)} />{/if}
              </div>
            {/each}
          </div>
        {/each}
      </div>

      <ul>
        {#each worn as slot (slot)}
          <li class:on={hovered === slot} on:mouseenter={() => (hovered = slot)} on:mouseleave={() => (hovered = '')}>
            {label(slot, slots[slot])}
            {#if slots[slot].imbuements?.length}
              <div class="imbuements">
                {#each slots[slot].imbuements ?? [] as i}
                  <span class="imbuement"><img src={i.image} alt="" width="32" height="32" />{i.name ?? 'Unknown imbuement'}</span>
                {/each}
              </div>
            {/if}
          </li>
        {/each}
      </ul>
    </div>
  </section>
{/if}

<style>
  section { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.1rem; min-width: 0; }
  .head { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
  h2 { margin: 0 0 0.7rem; font-size: 1rem; font-weight: 650; }
  .when { font-size: 0.76rem; color: var(--text3); }
  .body { display: flex; flex-wrap: wrap; gap: 1.2rem; align-items: flex-start; }

  /* The game's 34px slots at one and a half times their size. */
  .inventory { display: flex; gap: 5px; padding: 10px; background: #4a4a4a; border: 1px solid; border-color: #6e6e6e #2a2a2a #2a2a2a #6e6e6e; border-radius: 3px; }
  .column { display: grid; gap: 5px; align-content: start; padding-top: 21px; }
  .column.middle { padding-top: 0; }
  .slot { box-sizing: border-box; width: 50px; height: 50px; background: #262626; border: 1px solid; border-color: #161616 #6e6e6e #6e6e6e #161616; }
  .slot img { display: block; width: 48px; height: 48px; image-rendering: pixelated; }
  .slot.on { outline: 1px solid var(--gold); }

  ul { flex: 1 1 14rem; min-width: 0; list-style: none; margin: 0; padding: 0; font-size: 0.88rem; }
  li { padding: 0.2rem 0.4rem; border-radius: 4px; }
  li.on { background: var(--surface2); }
  .imbuements { display: flex; flex-wrap: wrap; gap: 0.3rem 0.9rem; margin: 0.25rem 0 0.2rem; }
  .imbuement { display: flex; align-items: center; gap: 0.45rem; color: var(--text2); font-size: 0.8rem; }
  .imbuement img { border-radius: 3px; }
</style>
