<script lang="ts">
  import { onMount } from 'svelte'
  import CharmPlanner from '../lib/CharmPlanner.svelte'
  import { api, type HuntingPlace, type HuntPreset } from '../lib/api'
  import {
    analyzeElements, getMod, ELEMENTS,
    type CreatureModifiers, type SelectedCreature, type Element,
  } from '../lib/huntPlanner'

  /** Preset to load on arrival, from the URL. */
  export let preset = ''

  const ELEMENT_ICONS: Record<Element, string> = {
    fire: '🔥', ice: '❄️', energy: '⚡', earth: '🌿', holy: '✨', death: '💀', physical: '⚔️',
  }
  const ELEMENT_COLORS: Record<Element, string> = {
    fire: '#f97316', ice: '#38bdf8', energy: '#8b5cf6', earth: '#16a34a',
    holy: '#eab308', death: '#a8a29e', physical: '#94a3b8',
  }

  let query         = ''
  let results: CreatureModifiers[] = []
  let searchLoading = false
  let selection: SelectedCreature[] = []
  let searchTimeout: ReturnType<typeof setTimeout>

  // Presets + hunting grounds
  let huntingPlaces: HuntingPlace[] = []
  let presets: HuntPreset[] = []
  let placeQuery  = ''      // hunting-ground text (source of truth for the preset)
  let placeOpen   = false
  let presetName  = ''
  let saving      = false

  $: mix = selection.map(s => ({ name: s.creature.name, count: s.proportion }))
  $: analysis = analyzeElements(selection)
  // Element column order follows the summary table (best-first).
  $: orderedElements = analysis.length ? analysis.map(r => r.element) : [...ELEMENTS]

  $: filteredPlaces = placeQuery.trim()
    ? huntingPlaces.filter(p => p.name.toLowerCase().includes(placeQuery.toLowerCase()))
    : huntingPlaces
  $: canSave = selection.length > 0 && (presetName.trim() || placeQuery.trim())

  onMount(async () => {
    try {
      [huntingPlaces, presets] = await Promise.all([api.huntingPlaces(), api.huntPresets()])
      const wanted = presets.find(p => p.name === preset)
      if (wanted) await loadPreset(wanted)
    } catch (e) {
      console.error('failed to load hunting places / presets', e)
    }
  })

  function pickPlace(name: string) {
    placeQuery = name
    placeOpen = false
    if (!presetName.trim()) presetName = name
  }

  async function savePreset() {
    const name = (presetName.trim() || placeQuery.trim())
    if (!name || selection.length === 0) return
    saving = true
    try {
      presets = await api.saveHuntPreset({
        name,
        hunting_place: placeQuery.trim() || null,
        creatures: mix,
      })
      presetName = name
    } catch (e) {
      console.error('save preset failed', e)
    } finally {
      saving = false
    }
  }

  async function loadPreset(p: HuntPreset) {
    try {
      const full = await api.resolveCreatures(p.creatures.map(c => c.name))
      const countByName = new Map(p.creatures.map(c => [c.name.toLowerCase(), c.count]))
      selection = full.map(c => ({
        creature: c,
        proportion: Math.max(1, countByName.get(c.name.toLowerCase()) ?? 1),
      }))
      placeQuery  = p.hunting_place ?? ''
      presetName  = p.name
    } catch (e) {
      console.error('load preset failed', e)
    }
  }

  async function deletePreset(name: string) {
    try {
      presets = await api.deleteHuntPreset(name)
    } catch (e) {
      console.error('delete preset failed', e)
    }
  }

  function onInput() {
    clearTimeout(searchTimeout)
    if (query.trim().length < 2) { results = []; return }
    searchTimeout = setTimeout(async () => {
      searchLoading = true
      try {
        results = await api.creatures(query)
      } catch (e) {
        console.error('creature search failed', e)
      } finally {
        searchLoading = false
      }
    }, 250)
  }

  function addCreature(c: CreatureModifiers) {
    if (selection.some(s => s.creature.name === c.name)) return
    selection = [...selection, { creature: c, proportion: 1 }]
    query = ''
    results = []
  }

  function removeCreature(name: string) {
    selection = selection.filter(s => s.creature.name !== name)
  }

  function updateProportion(name: string, value: number) {
    selection = selection.map(s =>
      s.creature.name === name ? { ...s, proportion: Math.max(1, value || 1) } : s
    )
  }

  // TibiaWiki page for a creature (MediaWiki scheme: spaces → underscores).
  function wikiUrl(name: string): string {
    return `https://tibia.fandom.com/wiki/${encodeURIComponent(name.replace(/ /g, '_'))}`
  }

  // Cell colour: green weakness, grey neutral, amber mild resist, red strong resist / immune.
  function modColor(mod: number): string {
    if (mod > 100) return 'var(--green)'
    if (mod === 100) return 'var(--text3)'
    if (mod >= 75) return 'var(--amber)'
    return 'var(--red)'
  }
</script>

<div class="hp-root">
  <div class="hp-intro">
    <h2 class="hp-title">Hunt Planner</h2>
    <p class="hp-sub">
      Add the creatures you expect to hunt and set their relative proportion. The planner shows
      which elements deal the most damage across your selection, and which creature each of your
      charms belongs on.
    </p>
  </div>

  <!-- Hunt presets -->
  <div class="hp-preset-panel">
    <div class="hp-preset-row">
      <div class="hp-place-wrap">
        <input
          class="hp-place-input"
          type="text"
          placeholder="Hunting ground (e.g. Warzone 2)…"
          bind:value={placeQuery}
          on:focus={() => { placeOpen = true }}
          on:input={() => { placeOpen = true }}
          on:blur={() => setTimeout(() => { placeOpen = false }, 150)}
        />
        {#if placeOpen && filteredPlaces.length > 0}
          <ul class="hp-dropdown">
            {#each filteredPlaces.slice(0, 80) as p}
              <li>
                <button class="hp-option" on:click={() => pickPlace(p.name)}>
                  <span class="hp-option-name">{p.name}</span>
                  {#if p.city}<span class="hp-option-meta">{p.city}</span>{/if}
                </button>
              </li>
            {/each}
            {#if filteredPlaces.length > 80}
              <li class="hp-more">{filteredPlaces.length - 80} more — type to narrow</li>
            {/if}
          </ul>
        {/if}
      </div>
      <input class="hp-preset-name" type="text" placeholder="Preset name" bind:value={presetName} />
      <button class="hp-save-btn" on:click={savePreset} disabled={!canSave || saving}>
        {saving ? 'Saving…' : 'Save preset'}
      </button>
    </div>
    {#if presets.length > 0}
      <div class="hp-preset-list">
        <span class="hp-preset-label">Load:</span>
        {#each presets as p}
          <span class="hp-preset-chip">
            <button class="hp-preset-load" on:click={() => loadPreset(p)}
              title={p.hunting_place ? `${p.hunting_place} · ${p.creatures.length} creatures` : `${p.creatures.length} creatures`}>
              {p.name}
            </button>
            <button class="hp-preset-del" on:click={() => deletePreset(p.name)} title="Delete preset">✕</button>
          </span>
        {/each}
      </div>
    {/if}
  </div>

  <!-- Creature search -->
  <div class="hp-search-wrap">
    <input
      class="hp-search"
      type="text"
      placeholder="Search creatures — e.g. Dragon, Hydra, Demon…"
      bind:value={query}
      on:input={onInput}
      on:blur={() => setTimeout(() => { results = [] }, 150)}
    />
    {#if searchLoading}<span class="hp-searching">Searching…</span>{/if}
    {#if results.length > 0}
      <ul class="hp-dropdown">
        {#each results as c}
          <li>
            <button class="hp-option" on:click={() => addCreature(c)}>
              <span class="hp-option-name">{c.name}</span>
              <span class="hp-option-meta">
                {[
                  c.hp != null ? `${c.hp.toLocaleString()} HP` : '',
                  c.exp != null ? `${c.exp.toLocaleString()} XP` : '',
                  c.bestiary_class ?? '',
                ].filter(Boolean).join(' · ')}
              </span>
            </button>
          </li>
        {/each}
      </ul>
    {/if}
  </div>

  {#if selection.length === 0}
    <div class="hp-empty">No creatures added yet. Search above to get started.</div>
  {:else}
    <!-- Aggregated element effectiveness -->
    <div class="hp-agg">
      <h3 class="hp-agg-title">Element Effectiveness</h3>
      {#each analysis as r, i}
        <div class="hp-agg-row" style="--accent: {ELEMENT_COLORS[r.element]}">
          <span class="hp-agg-icon">{ELEMENT_ICONS[r.element]}</span>
          <span class="hp-agg-name">{r.element}</span>
          <span class="hp-agg-mod">{r.weightedMod.toFixed(1)}%</span>
          {#if i === 0 && !r.hasImmunity}
            <span class="hp-badge hp-badge-best">Best</span>
          {/if}
          {#if r.hasImmunity}
            <span class="hp-badge hp-badge-immune">Immune: {r.immuneCreatures.join(', ')}</span>
          {/if}
        </div>
      {/each}
    </div>

    <!-- Selected creatures + element % (columns ordered as in the summary) -->
    <div class="hp-matrix">
      <h3 class="hp-agg-title">Selected Creatures</h3>
      <div class="hp-matrix-scroll">
        <table class="hp-mtable">
          <thead>
            <tr>
              <th class="hp-mth-name"></th>
              {#each orderedElements as element}
                <th title={element}>{ELEMENT_ICONS[element]}</th>
              {/each}
              <th class="hp-mth-remove"></th>
            </tr>
          </thead>
          <tbody>
            {#each selection as entry (entry.creature.name)}
              <tr>
                <td class="hp-mtd-creature">
                  <div class="hp-creature">
                    {#if entry.creature.image_url}
                      <img class="hp-sprite" src={entry.creature.image_url} alt={entry.creature.name}
                        on:error={(e) => { (e.currentTarget as HTMLImageElement).style.visibility = 'hidden' }} />
                    {:else}
                      <div class="hp-sprite hp-sprite-empty"></div>
                    {/if}
                    <div class="hp-card-info">
                      <a class="hp-card-name" href={wikiUrl(entry.creature.name)}
                        target="_blank" rel="noopener noreferrer"
                        title="Open {entry.creature.name} on TibiaWiki">{entry.creature.name}</a>
                      <span class="hp-card-stats">
                        {#if entry.creature.hp != null}<span class="hp-stat">{entry.creature.hp.toLocaleString()} HP</span>{/if}
                        {#if entry.creature.exp != null}<span class="hp-stat">{entry.creature.exp.toLocaleString()} XP</span>{/if}
                        {#if entry.creature.bestiary_class}<span class="hp-stat hp-stat-class">{entry.creature.bestiary_class}</span>{/if}
                      </span>
                    </div>
                    <label class="hp-prop">
                      <span>×</span>
                      <input type="number" min="1" max="99" value={entry.proportion}
                        on:input={(e) => updateProportion(entry.creature.name, parseInt((e.target as HTMLInputElement).value))} />
                    </label>
                  </div>
                </td>
                {#each orderedElements as element}
                  {@const mod = getMod(entry.creature, element)}
                  <td class="hp-mcell" style="color: {mod === null ? 'var(--text3)' : modColor(mod)}">
                    {mod === null ? '?' : `${mod}`}
                  </td>
                {/each}
                <td class="hp-mtd-remove">
                  <button class="hp-remove" on:click={() => removeCreature(entry.creature.name)} title="Remove">✕</button>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>

    <CharmPlanner {mix} />
  {/if}
</div>

<style>
  .hp-root  { padding: 1.5rem 2rem; max-width: 1040px; margin-left: max(0px, calc((100% - var(--page)) / 2)); display: flex; flex-direction: column; gap: 1.25rem; }
  .hp-title { margin: 0; font-size: 1.1rem; font-weight: 600; color: var(--text); }
  .hp-sub   { margin: 0.35rem 0 0; font-size: 0.82rem; color: var(--text2); line-height: 1.45; }

  /* Search */
  .hp-search-wrap { position: relative; }
  .hp-search {
    width: 100%; background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); font-size: 0.88rem; padding: 0.5rem 0.75rem; transition: border-color 0.15s;
  }
  .hp-search:focus { outline: 2px solid var(--blue); outline-offset: -1px; }
  .hp-searching { position: absolute; right: 0.75rem; top: 0.6rem; font-size: 0.78rem; color: var(--text3); }
  .hp-dropdown {
    position: absolute; top: calc(100% + 4px); left: 0; z-index: 100; width: 100%;
    background: var(--surface); border: 1px solid var(--border2); border-radius: 8px;
    list-style: none; margin: 0; padding: 0.25rem 0; max-height: 320px; overflow-y: auto;
    box-shadow: 0 6px 16px rgba(0,0,0,0.4);
  }
  .hp-option {
    display: flex; justify-content: space-between; align-items: center; gap: 0.75rem;
    width: 100%; background: none; border: none; text-align: left; cursor: pointer;
    color: var(--text); font-size: 0.85rem; padding: 0.4rem 0.8rem;
  }
  .hp-option:hover { background: var(--surface2); }
  .hp-option-meta { font-size: 0.72rem; color: var(--text3); white-space: nowrap; }

  .hp-empty {
    border: 1px dashed var(--border2); border-radius: 8px; padding: 2.5rem 1rem;
    text-align: center; color: var(--text3); font-size: 0.85rem;
  }
  .hp-more { font-size: 0.72rem; color: var(--text3); padding: 0.25rem 0.8rem; font-style: italic; }

  /* Hunt presets */
  .hp-preset-panel {
    border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
    padding: 0.75rem 1rem; display: flex; flex-direction: column; gap: 0.6rem;
  }
  .hp-preset-row { display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; }
  .hp-place-wrap { position: relative; flex: 1 1 220px; min-width: 180px; }
  .hp-place-input, .hp-preset-name {
    width: 100%; background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); font-size: 0.82rem; padding: 0.35rem 0.6rem;
  }
  .hp-preset-name { flex: 0 1 180px; width: auto; }
  .hp-place-input:focus, .hp-preset-name:focus { outline: 2px solid var(--blue); outline-offset: -1px; }
  .hp-save-btn {
    flex-shrink: 0; background: var(--gold); border: 1px solid var(--gold); color: var(--on-gold);
    border-radius: 6px; font-size: 0.8rem; font-weight: 500; padding: 0.35rem 0.85rem; cursor: pointer;
    transition: background 0.15s, opacity 0.15s;
  }
  .hp-save-btn:hover:not(:disabled) { background: var(--gold-h); }
  .hp-save-btn:disabled { opacity: 0.45; cursor: not-allowed; }

  .hp-preset-list { display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }
  .hp-preset-label { font-size: 0.75rem; color: var(--text3); }
  .hp-preset-chip {
    display: inline-flex; align-items: stretch; border: 1px solid var(--border2);
    border-radius: 5px; overflow: hidden; background: var(--surface2);
  }
  .hp-preset-load {
    background: none; border: none; color: var(--text); cursor: pointer;
    font-size: 0.78rem; padding: 0.2rem 0.55rem;
  }
  .hp-preset-load:hover { background: var(--border); }
  .hp-preset-del {
    background: none; border: none; border-left: 1px solid var(--border2); color: var(--text3);
    cursor: pointer; font-size: 0.7rem; padding: 0.2rem 0.4rem;
  }
  .hp-preset-del:hover { color: var(--red); background: rgba(239,68,68,0.12); }

  /* Aggregated results */
  .hp-agg {
    border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
    padding: 0.85rem 1rem; display: flex; flex-direction: column; gap: 0.4rem;
  }
  .hp-agg-title {
    margin: 0 0 0.35rem; font-size: 0.72rem; font-weight: 600; letter-spacing: 0.05em;
    text-transform: uppercase; color: var(--text3);
  }
  .hp-agg-row {
    display: flex; align-items: center; gap: 0.75rem; padding: 0.4rem 0.65rem;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
    border-radius: 6px;
  }
  .hp-agg-icon { width: 1.4rem; text-align: center; font-size: 1rem; }
  .hp-agg-name { flex: 1; text-transform: capitalize; font-weight: 500; font-size: 0.85rem; color: var(--text); }
  .hp-agg-mod  { font-variant-numeric: tabular-nums; font-weight: 600; font-size: 0.83rem; color: var(--text); }
  .hp-badge { font-size: 0.7rem; padding: 0.1rem 0.5rem; border-radius: 999px; white-space: nowrap; }
  .hp-badge-best   { background: rgba(255,255,255,0.12); color: var(--text); }
  .hp-badge-immune { background: rgba(239,68,68,0.18); color: #fca5a5; border: 1px solid rgba(239,68,68,0.4); }

  /* Creature cell controls */
  .hp-sprite { width: 32px; height: 32px; object-fit: contain; image-rendering: pixelated; flex-shrink: 0; }
  .hp-sprite-empty { background: var(--surface2); border-radius: 4px; }
  .hp-card-info { display: flex; flex-direction: column; gap: 0.1rem; min-width: 0; text-align: left; }
  .hp-card-name {
    font-size: 1.05rem; font-weight: 600; color: var(--text); white-space: nowrap; text-align: left;
    text-decoration: none; cursor: pointer; transition: color 0.15s;
  }
  .hp-card-name:hover { color: var(--blue); text-decoration: underline; }
  .hp-card-stats { display: flex; align-items: center; gap: 0.45rem; white-space: nowrap; }
  .hp-stat { font-size: 0.72rem; color: var(--text3); font-variant-numeric: tabular-nums; }
  .hp-stat + .hp-stat::before { content: '·'; margin-right: 0.45rem; color: var(--border2); }
  .hp-stat-class {
    color: var(--text2); background: var(--surface2); border: 1px solid var(--border2);
    border-radius: 3px; padding: 0.02rem 0.3rem;
  }
  .hp-stat-class::before { content: none !important; }
  .hp-prop { display: flex; align-items: center; gap: 0.3rem; color: var(--text3); font-size: 0.85rem; flex-shrink: 0; margin-left: auto; padding-left: 1.5rem; }
  .hp-prop input {
    width: 5rem; background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px;
    color: var(--text); text-align: center; font-size: 0.85rem; font-weight: 600; padding: 0.35rem 0.3rem;
  }
  .hp-prop input:focus { outline: 2px solid var(--blue); outline-offset: -1px; }
  .hp-mtd-remove { text-align: right; padding-left: 0.5rem; }
  .hp-remove {
    background: none; border: none; color: var(--text3); cursor: pointer; font-size: 0.85rem;
    padding: 0.15rem 0.35rem; border-radius: 3px; flex-shrink: 0;
  }
  .hp-remove:hover { color: var(--red); background: rgba(239,68,68,0.1); }

  /* Selected creatures + element % table */
  .hp-matrix {
    border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
    padding: 0.85rem 1rem;
  }
  .hp-matrix-scroll { overflow-x: auto; margin-top: 0.35rem; }
  .hp-mtable { border-collapse: collapse; font-size: 0.8rem; width: 100%; }
  .hp-mtable th, .hp-mtable td { padding: 0.35rem 0.55rem; text-align: center; }
  .hp-mtable thead th { font-size: 0.95rem; border-bottom: 1px solid var(--border); }
  .hp-mth-name { text-align: left; }
  .hp-mtd-creature {
    text-align: left; position: sticky; left: 0; background: var(--surface);
  }
  .hp-creature { display: flex; align-items: center; gap: 0.5rem; white-space: nowrap; }
  .hp-mcell { font-variant-numeric: tabular-nums; font-weight: 600; }
  .hp-mtable tbody tr:not(:last-child) td { border-bottom: 1px solid var(--border); }
</style>
