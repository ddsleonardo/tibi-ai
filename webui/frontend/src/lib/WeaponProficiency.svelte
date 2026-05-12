<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type WeaponEntry, type ProficiencyPerk } from './api'

  // The gold border frame is the same for every perk
  const BORDER_URL = 'https://static.wikia.nocookie.net/tibia/images/2/25/Weapon_Proficiency_Border_Active.png/revision/latest?cb=20250625211543&path-prefix=en'

  let weapons: WeaponEntry[] = []
  let query = ''
  let selected: WeaponEntry | null = null
  let open = false
  let loading = true

  $: filtered = query.trim()
    ? weapons.filter(w => w.name.toLowerCase().includes(query.toLowerCase()))
    : weapons

  onMount(async () => {
    try {
      weapons = await api.weapons()
    } catch (e) {
      console.error('Failed to load weapons', e)
    } finally {
      loading = false
    }
  })

  function pick(w: WeaponEntry) {
    selected = w
    query = w.name
    open = false
  }

  function clear() {
    selected = null
    query = ''
    open = false
  }

  function onInput() {
    open = true
    if (selected && query !== selected.name) selected = null
  }
</script>

<div class="wp-root">
  <div class="wp-header">
    <span class="wp-title">Weapon Proficiency</span>
    <div class="wp-search-wrap">
      <input
        class="wp-search"
        type="text"
        placeholder={loading ? 'Loading…' : 'Search weapon…'}
        bind:value={query}
        on:input={onInput}
        on:focus={() => { open = true }}
        on:blur={() => setTimeout(() => { open = false }, 150)}
        disabled={loading}
      />
      {#if selected}
        <button class="wp-clear" on:click={clear} title="Clear">✕</button>
      {/if}
      {#if open && filtered.length > 0}
        <ul class="wp-dropdown">
          {#each filtered.slice(0, 50) as w}
            <li>
              <button class="wp-option" on:click={() => pick(w)}>{w.name}</button>
            </li>
          {/each}
          {#if filtered.length > 50}
            <li class="wp-more">{filtered.length - 50} more — type to narrow</li>
          {/if}
        </ul>
      {/if}
    </div>
  </div>

  {#if selected}
    <div class="wp-table-wrap">
      <div class="wp-tier-headers">
        {#each selected.proficiency as _, i}
          <div class="wp-tier-label">Tier {i + 1}</div>
        {/each}
      </div>
      <div class="wp-table" style="--cols: {selected.proficiency.length}">
        {#each selected.proficiency as tier}
          <div class="wp-tier-col">
            {#each tier as perk}
              <div class="wp-perk">
                <div class="wp-icon-wrap" title={perk.title}>
                  {#if perk.img}
                    <img class="wp-icon-border" src={BORDER_URL} alt="" aria-hidden="true" />
                    <img class="wp-icon-main" src={perk.img} alt={perk.title} />
                  {/if}
                  {#if perk.small_img}
                    <img class="wp-icon-small" src={perk.small_img} alt="" aria-hidden="true" />
                  {/if}
                </div>
                <div class="wp-perk-text">{perk.text}</div>
              </div>
            {/each}
          </div>
        {/each}
      </div>
    </div>
  {:else if !loading}
    <p class="wp-hint">Search for a weapon to see its proficiency table.</p>
  {/if}
</div>

<style>
  .wp-root { display: flex; flex-direction: column; gap: 0.75rem; }

  /* ── Header ──────────────────────────────────────────────────────────────── */
  .wp-header { display: flex; align-items: center; gap: 0.75rem; flex-wrap: wrap; }
  .wp-title  { font-size: 0.82rem; font-weight: 600; color: var(--text2); white-space: nowrap; }

  .wp-search-wrap { position: relative; }
  .wp-search {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px;
    color: var(--text); font-size: 0.82rem; padding: 0.25rem 1.8rem 0.25rem 0.55rem;
    width: 16rem; transition: border-color 0.15s;
  }
  .wp-search:focus { outline: 2px solid var(--blue); outline-offset: -1px; }
  .wp-search:disabled { opacity: 0.5; }

  .wp-clear {
    position: absolute; right: 0.35rem; top: 50%; transform: translateY(-50%);
    background: none; border: none; color: var(--text3); cursor: pointer;
    font-size: 0.72rem; line-height: 1; padding: 0.15rem;
  }
  .wp-clear:hover { color: var(--text); }

  .wp-dropdown {
    position: absolute; top: calc(100% + 3px); left: 0; z-index: 100;
    background: var(--surface); border: 1px solid var(--border2); border-radius: 6px;
    list-style: none; margin: 0; padding: 0.25rem 0;
    max-height: 220px; overflow-y: auto; width: 100%; min-width: 16rem;
    box-shadow: 0 4px 12px rgba(0,0,0,0.3);
  }
  .wp-option {
    display: block; width: 100%; background: none; border: none; text-align: left;
    color: var(--text); font-size: 0.82rem; padding: 0.3rem 0.65rem; cursor: pointer;
  }
  .wp-option:hover { background: var(--surface2); }
  .wp-more { font-size: 0.72rem; color: var(--text3); padding: 0.25rem 0.65rem; font-style: italic; }

  /* ── Table ───────────────────────────────────────────────────────────────── */
  .wp-table-wrap { overflow-x: auto; }

  .wp-tier-headers {
    display: grid;
    grid-template-columns: repeat(var(--cols, 7), 1fr);
    gap: 4px; margin-bottom: 2px;
  }
  .wp-tier-label {
    font-size: 0.65rem; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.05em; color: var(--text3); text-align: center;
  }

  .wp-table {
    display: grid;
    grid-template-columns: repeat(var(--cols, 7), 1fr);
    gap: 4px;
    background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 6px;
  }

  .wp-tier-col {
    display: flex; flex-direction: column; gap: 6px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 5px; padding: 6px; align-items: center;
  }

  /* ── Perk block ──────────────────────────────────────────────────────────── */
  .wp-perk { display: flex; flex-direction: column; align-items: center; gap: 4px; width: 100%; }

  .wp-icon-wrap {
    position: relative;
    width: 38px; height: 38px; flex-shrink: 0;
  }
  .wp-icon-border {
    position: absolute; inset: 0; width: 100%; height: 100%; object-fit: fill;
  }
  .wp-icon-main {
    position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain;
  }
  .wp-icon-small {
    position: absolute; top: 1px; right: 1px; z-index: 2;
    width: 16px; height: 16px;
  }

  .wp-perk-text {
    font-size: 0.62rem; color: var(--text2); text-align: center;
    line-height: 1.3; word-break: break-word;
  }

  /* ── Hint ────────────────────────────────────────────────────────────────── */
  .wp-hint { font-size: 0.78rem; color: var(--text3); font-style: italic; margin: 0; }
</style>
