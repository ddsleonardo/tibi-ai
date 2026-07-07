<script lang="ts">
  import { api } from '../lib/api'
  import {
    analyzeElements, getMod, ELEMENTS,
    type CreatureModifiers, type SelectedCreature, type Element,
  } from '../lib/huntPlanner'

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
  let expanded      = new Set<string>()
  let searchTimeout: ReturnType<typeof setTimeout>

  $: analysis = analyzeElements(selection)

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

  function toggleBars(name: string) {
    const next = new Set(expanded)
    if (next.has(name)) next.delete(name)
    else next.add(name)
    expanded = next
  }

  // ── ElementBars helpers ──────────────────────────────────────────────
  function barWidth(mod: number): string {
    return `${Math.min((mod / 150) * 100, 100)}%`
  }
  function modColor(mod: number): string {
    if (mod > 100) return 'var(--green)'
    if (mod === 100) return 'var(--text3)'
    if (mod >= 75) return 'var(--amber)'
    return 'var(--red)'
  }
  function sortedElements(c: CreatureModifiers): Element[] {
    return [...ELEMENTS].sort((a, b) => {
      const ma = getMod(c, a), mb = getMod(c, b)
      if (ma === null && mb === null) return 0
      if (ma === null) return 1
      if (mb === null) return -1
      return mb - ma
    })
  }
</script>

<div class="hp-root">
  <div class="hp-intro">
    <h2 class="hp-title">Hunt Planner</h2>
    <p class="hp-sub">
      Add the creatures you expect to hunt and set their relative proportion. The planner shows
      which elements deal the most damage across your selection.
    </p>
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
                {c.hp ? `${c.hp} HP` : ''}{c.hp && c.exp ? ' · ' : ''}{c.exp ? `${c.exp} XP` : ''}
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

    <!-- Selected creatures -->
    <div class="hp-selection">
      {#each selection as entry (entry.creature.name)}
        {@const isOpen = expanded.has(entry.creature.name)}
        <div class="hp-card" class:is-open={isOpen}>
          <div class="hp-card-head">
            <button class="hp-expand" class:rotated={isOpen}
              on:click={() => toggleBars(entry.creature.name)} title={isOpen ? 'Collapse' : 'Expand'}>▶</button>
            {#if entry.creature.image_url}
              <img class="hp-sprite" src={entry.creature.image_url} alt={entry.creature.name}
                on:error={(e) => { (e.currentTarget as HTMLImageElement).style.visibility = 'hidden' }} />
            {:else}
              <div class="hp-sprite hp-sprite-empty"></div>
            {/if}
            <span class="hp-card-name">{entry.creature.name}</span>
            <label class="hp-prop">
              <span>×</span>
              <input type="number" min="1" max="99" value={entry.proportion}
                on:input={(e) => updateProportion(entry.creature.name, parseInt((e.target as HTMLInputElement).value))} />
            </label>
            <button class="hp-remove" on:click={() => removeCreature(entry.creature.name)} title="Remove">✕</button>
          </div>
          {#if isOpen}
            <div class="hp-bars">
              {#each sortedElements(entry.creature) as element}
                {@const mod = getMod(entry.creature, element)}
                <div class="hp-bar-row">
                  <span class="hp-bar-icon">{ELEMENT_ICONS[element]}</span>
                  {#if mod === null}
                    <span class="hp-bar-val" style="color: var(--text3)">?</span>
                    <div class="hp-bar-track"></div>
                  {:else if mod === 0}
                    <span class="hp-bar-val" style="color: var(--red)">0%</span>
                    <div class="hp-bar-track"><span class="hp-immune">IMMUNE</span></div>
                  {:else}
                    <span class="hp-bar-val" style="color: {modColor(mod)}">{mod}%</span>
                    <div class="hp-bar-track">
                      <div class="hp-bar-fill" style="width: {barWidth(mod)}; background: {ELEMENT_COLORS[element]}; opacity: {mod > 100 ? 1 : 0.5}"></div>
                    </div>
                  {/if}
                </div>
              {/each}
            </div>
          {/if}
        </div>
      {/each}
    </div>
  {/if}
</div>

<style>
  .hp-root  { padding: 1.5rem 2rem; max-width: 760px; display: flex; flex-direction: column; gap: 1.25rem; }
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

  /* Selection grid */
  .hp-selection { display: flex; flex-wrap: wrap; gap: 0.5rem; }
  .hp-card { border: 1px solid var(--border); border-radius: 8px; background: var(--surface); }
  .hp-card.is-open { width: 100%; }
  .hp-card-head { display: flex; align-items: center; gap: 0.6rem; padding: 0.5rem 0.7rem; }
  .hp-expand {
    background: none; border: none; color: var(--text3); cursor: pointer; font-size: 0.6rem;
    padding: 0.15rem; transition: transform 0.15s, color 0.15s; flex-shrink: 0;
  }
  .hp-expand:hover { color: var(--text); }
  .hp-expand.rotated { transform: rotate(90deg); }
  .hp-sprite { width: 32px; height: 32px; object-fit: contain; image-rendering: pixelated; flex-shrink: 0; }
  .hp-sprite-empty { background: var(--surface2); border-radius: 4px; }
  .hp-card-name { font-size: 0.85rem; font-weight: 500; color: var(--text); white-space: nowrap; }
  .hp-prop { display: flex; align-items: center; gap: 0.25rem; color: var(--text3); font-size: 0.75rem; flex-shrink: 0; }
  .hp-prop input {
    width: 2.6rem; background: var(--surface2); border: 1px solid var(--border2); border-radius: 4px;
    color: var(--text); text-align: center; font-size: 0.78rem; padding: 0.15rem 0.2rem;
  }
  .hp-prop input:focus { outline: 1px solid var(--blue); }
  .hp-remove {
    background: none; border: none; color: var(--text3); cursor: pointer; font-size: 0.75rem;
    padding: 0.1rem 0.25rem; border-radius: 3px; flex-shrink: 0; margin-left: 0.1rem;
  }
  .hp-remove:hover { color: var(--red); background: rgba(239,68,68,0.1); }

  /* Element bars */
  .hp-bars { padding: 0 0.7rem 0.7rem 0.7rem; display: flex; flex-direction: column; gap: 0.25rem; }
  .hp-bar-row { display: flex; align-items: center; gap: 0.5rem; font-size: 0.75rem; }
  .hp-bar-icon { width: 1.3rem; text-align: center; }
  .hp-bar-val { width: 2.5rem; text-align: right; font-variant-numeric: tabular-nums; font-weight: 700; font-size: 0.72rem; }
  .hp-bar-track { flex: 1; height: 0.7rem; display: flex; align-items: center; }
  .hp-bar-fill { height: 100%; border-radius: 999px; transition: width 0.2s; }
  .hp-immune { font-size: 0.62rem; font-weight: 600; color: var(--text3); letter-spacing: 0.05em; }
</style>
