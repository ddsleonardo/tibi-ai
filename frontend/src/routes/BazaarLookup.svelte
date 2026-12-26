<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type BazaarItem } from '../lib/api'

  let items: BazaarItem[] = []
  let query       = ''
  let selected: string | null = null
  let open        = false
  let loading     = true
  let error       = ''
  let maxDepth    = 99
  let excluded    = new Set<string>()

  type SubgraphEntry = { item: BazaarItem; depth: number; via: string }
  type DepthGroup    = { depth: number; label: string; entries: SubgraphEntry[] }

  $: allIngredients = [...new Set(items.flatMap(i => i.ingredients.map(x => x.name)))].sort()
  $: filtered = query.trim()
    ? allIngredients.filter(n => n.toLowerCase().includes(query.toLowerCase()))
    : allIngredients

  $: subgraph = (() => {
    if (!selected || items.length === 0) return null

    const ingToItems = new Map<string, BazaarItem[]>()
    for (const it of items) {
      for (const ing of it.ingredients) {
        if (!ingToItems.has(ing.name)) ingToItems.set(ing.name, [])
        ingToItems.get(ing.name)!.push(it)
      }
    }

    const visitedIngredients = new Set<string>([selected])
    const visitedItems       = new Map<string, SubgraphEntry>()
    const queue: { ing: string; depth: number }[] = [{ ing: selected, depth: 0 }]

    while (queue.length > 0) {
      const { ing, depth } = queue.shift()!
      if (depth > maxDepth) continue
      for (const item of ingToItems.get(ing) ?? []) {
        if (visitedItems.has(item.name) || excluded.has(item.name)) continue
        visitedItems.set(item.name, { item, depth, via: ing })
        if (depth < maxDepth) {
          for (const other of item.ingredients) {
            if (!visitedIngredients.has(other.name)) {
              visitedIngredients.add(other.name)
              queue.push({ ing: other.name, depth: depth + 1 })
            }
          }
        }
      }
    }

    // How many subgraph items use each ingredient
    const ingItemCount = new Map<string, number>()
    for (const { item } of visitedItems.values()) {
      for (const ing of item.ingredients) {
        ingItemCount.set(ing.name, (ingItemCount.get(ing.name) ?? 0) + 1)
      }
    }

    // Group by depth
    const byDepth = new Map<number, SubgraphEntry[]>()
    for (const entry of visitedItems.values()) {
      if (!byDepth.has(entry.depth)) byDepth.set(entry.depth, [])
      byDepth.get(entry.depth)!.push(entry)
    }
    for (const g of byDepth.values()) g.sort((a, b) => a.item.name.localeCompare(b.item.name))

    const depthGroups: DepthGroup[] = [...byDepth.keys()].sort((a, b) => a - b).map(d => {
      const entries = byDepth.get(d)!
      const vias = [...new Set(entries.map(e => e.via))]
      let label: string
      if (d === 0) {
        label = `Direct — requires ${selected}`
      } else if (vias.length === 1) {
        label = `Via ${vias[0]}`
      } else if (vias.length <= 3) {
        label = `Via ${vias.slice(0, -1).join(', ')} or ${vias[vias.length - 1]}`
      } else {
        label = `Level ${d} connections (via ${vias.length} different ingredients)`
      }
      return { depth: d, label, entries }
    })

    // Totals across all items in cluster
    const totals = new Map<string, number>()
    for (const { item } of visitedItems.values()) {
      for (const ing of item.ingredients) {
        totals.set(ing.name, Math.max(totals.get(ing.name) ?? 0, ing.qty))
      }
    }
    const sortedTotals = [...totals.entries()].sort((a, b) => {
      if (a[0] === selected) return -1
      if (b[0] === selected) return 1
      return b[1] - a[1]
    })

    // Max depth present in the full (unlimited) cluster — for the depth slider
    // We re-run a quick BFS without maxDepth to get the true max
    const fullVisited = new Set<string>([selected])
    const fullQueue: { ing: string; depth: number }[] = [{ ing: selected, depth: 0 }]
    let trueMaxDepth = 0
    const fullVisitedItems = new Set<string>()
    while (fullQueue.length > 0) {
      const { ing, depth } = fullQueue.shift()!
      for (const item of ingToItems.get(ing) ?? []) {
        if (fullVisitedItems.has(item.name) || excluded.has(item.name)) continue
        fullVisitedItems.add(item.name)
        trueMaxDepth = Math.max(trueMaxDepth, depth)
        for (const other of item.ingredients) {
          if (!fullVisited.has(other.name)) {
            fullVisited.add(other.name)
            fullQueue.push({ ing: other.name, depth: depth + 1 })
          }
        }
      }
    }

    return {
      depthGroups,
      sortedTotals,
      ingItemCount,
      totalItems: visitedItems.size,
      fullClusterSize: fullVisitedItems.size,
      trueMaxDepth,
      subgraphIngredients: visitedIngredients,
    }
  })()

  // Reset controls when a new ingredient is selected
  $: if (selected) { maxDepth = 99; excluded = new Set<string>() }

  onMount(async () => {
    try {
      items = await api.bazaar()
    } catch (e) {
      error = String(e)
    } finally {
      loading = false
    }
  })

  function pick(name: string) { selected = name; query = name; open = false }
  function clear() { selected = null; query = ''; open = false; maxDepth = 99; excluded = new Set<string>() }
  function onInput() { open = true; if (selected && query !== selected) selected = null }

  function toggleExclude(itemName: string) {
    const next = new Set(excluded)
    if (next.has(itemName)) next.delete(itemName)
    else next.add(itemName)
    excluded = next
  }

  const DEPTH_STEPS = [1, 2, 3, 5]
</script>

<div class="bl-root">
  <!-- ── Search bar ──────────────────────────────────────────────────── -->
  <div class="bl-header">
    <h2 class="bl-title">FF12 Bazaar</h2>
    <div class="bl-search-wrap">
      <input
        class="bl-search"
        type="text"
        placeholder={loading ? 'Loading…' : 'Search ingredient…'}
        bind:value={query}
        on:input={onInput}
        on:focus={() => { open = true }}
        on:blur={() => setTimeout(() => { open = false }, 150)}
        disabled={loading}
      />
      {#if selected}
        <button class="bl-clear" on:click={clear} title="Clear">✕</button>
      {/if}
      {#if open && filtered.length > 0}
        <ul class="bl-dropdown">
          {#each filtered.slice(0, 80) as name}
            <li><button class="bl-option" on:click={() => pick(name)}>{name}</button></li>
          {/each}
          {#if filtered.length > 80}
            <li class="bl-more">{filtered.length - 80} more — type to narrow</li>
          {/if}
        </ul>
      {/if}
    </div>
    {#if subgraph}
      <span class="bl-cluster-badge">
        {subgraph.totalItems} item{subgraph.totalItems === 1 ? '' : 's'}
        {#if subgraph.totalItems < subgraph.fullClusterSize}
          <span class="bl-cluster-of">of {subgraph.fullClusterSize} total</span>
        {/if}
      </span>
    {/if}
  </div>

  <!-- ── Depth control (only shown when cluster is large) ───────────── -->
  {#if subgraph && subgraph.fullClusterSize > 10}
    <div class="bl-depth-bar">
      <span class="bl-depth-label">Expansion depth:</span>
      {#each DEPTH_STEPS as d}
        <button
          class="bl-depth-btn"
          class:active={maxDepth === d}
          on:click={() => { maxDepth = d }}
        >{d}</button>
      {/each}
      <button
        class="bl-depth-btn"
        class:active={maxDepth === 99}
        on:click={() => { maxDepth = 99 }}
      >All</button>
      <span class="bl-depth-note">
        {subgraph.trueMaxDepth} level{subgraph.trueMaxDepth === 1 ? '' : 's'} in full cluster ({subgraph.fullClusterSize} items)
      </span>
    </div>
  {/if}

  <!-- ── Excluded items bar ────────────────────────────────────────────── -->
  {#if excluded.size > 0}
    <div class="bl-excluded-bar">
      <span class="bl-excluded-label">Excluded:</span>
      {#each [...excluded].sort() as name}
        <button class="bl-excluded-tag" on:click={() => toggleExclude(name)} title="Re-include">
          {name} <span class="bl-excluded-restore">↺</span>
        </button>
      {/each}
    </div>
  {/if}

  {#if error}
    <p class="bl-hint bl-error">Failed to load bazaar data: {error}</p>
  {:else if loading}
    <p class="bl-hint">Loading…</p>
  {:else if !selected}
    <p class="bl-hint">Search for an ingredient to see the full connected recipe tree.</p>
  {:else if !subgraph || subgraph.totalItems === 0}
    <p class="bl-hint">No recipes found for "{selected}".</p>
  {:else}

    <!-- ── Totals ──────────────────────────────────────────────────────── -->
    <div class="bl-totals">
      <div class="bl-totals-header">
        <span class="bl-totals-title">Sell to unlock all {subgraph.totalItems} item{subgraph.totalItems === 1 ? '' : 's'}</span>
        <span class="bl-totals-hint">(max per ingredient — sell once, buy everything)</span>
      </div>
      <ul class="bl-totals-list">
        {#each subgraph.sortedTotals as [ing, qty]}
          {@const isTarget = ing === selected}
          {@const count = subgraph.ingItemCount.get(ing) ?? 0}
          <li class="bl-total-row" class:is-target={isTarget}>
            <span class="bl-total-qty">×{qty}</span>
            <span class="bl-total-name">{ing}</span>
            {#if count > 1}
              <span class="bl-total-count">{count} items</span>
            {/if}
          </li>
        {/each}
      </ul>
    </div>

    <!-- ── Recipe tree ─────────────────────────────────────────────────── -->
    <div class="bl-tree">
      {#each subgraph.depthGroups as group}
        <details class="bl-group" open={group.depth <= 1}>
          <summary class="bl-group-summary">
            <span class="bl-group-label">{group.label}</span>
            <span class="bl-group-count">{group.entries.length}</span>
          </summary>
          <div class="bl-group-cards">
            {#each group.entries as { item, depth, via }}
              <div class="bl-card">
                <div class="bl-card-header">
                  <span class="bl-item-name">{item.name}</span>
                  <span class="bl-arrow">→</span>
                  <span class="bl-contents">{item.contents}</span>
                  <button class="bl-exclude-btn" on:click={() => toggleExclude(item.name)} title="Exclude this item">✕</button>
                </div>
                <ul class="bl-ingredients">
                  {#each item.ingredients as ing}
                    {@const isTarget = ing.name === selected}
                    {@const isVia    = ing.name === via && depth > 0}
                    {@const isShared = !isTarget && !isVia && (subgraph.ingItemCount.get(ing.name) ?? 0) > 1}
                    <li class="bl-ing-row"
                      class:is-target={isTarget}
                      class:is-via={isVia}
                      class:is-shared={isShared}
                    >
                      <span class="bl-ing-qty">×{ing.qty}</span>
                      <span class="bl-ing-name">{ing.name}</span>
                    </li>
                  {/each}
                </ul>
              </div>
            {/each}
          </div>
        </details>
      {/each}
    </div>

  {/if}
</div>

<style>
  .bl-root  { padding: 1.5rem 2rem; max-width: 960px; margin-left: max(0px, calc((100% - var(--page)) / 2)); }
  .bl-title { margin: 0; font-size: 1.1rem; font-weight: 600; color: var(--text); }
  .bl-header {
    display: flex; align-items: center; gap: 0.75rem; flex-wrap: wrap;
    margin-bottom: 0.75rem;
  }
  .bl-hint  { font-size: 0.82rem; color: var(--text3); font-style: italic; margin: 0.5rem 0 0; }
  .bl-error { color: var(--red); }

  /* Search */
  .bl-search-wrap { position: relative; }
  .bl-search {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px;
    color: var(--text); font-size: 0.85rem; padding: 0.3rem 1.8rem 0.3rem 0.6rem;
    width: 18rem; transition: border-color 0.15s;
  }
  .bl-search:focus    { outline: 2px solid var(--blue); outline-offset: -1px; }
  .bl-search:disabled { opacity: 0.5; }
  .bl-clear {
    position: absolute; right: 0.35rem; top: 50%; transform: translateY(-50%);
    background: none; border: none; color: var(--text3); cursor: pointer;
    font-size: 0.72rem; padding: 0.15rem;
  }
  .bl-clear:hover { color: var(--text); }
  .bl-dropdown {
    position: absolute; top: calc(100% + 3px); left: 0; z-index: 100;
    background: var(--surface); border: 1px solid var(--border2); border-radius: 6px;
    list-style: none; margin: 0; padding: 0.25rem 0;
    max-height: 260px; overflow-y: auto; width: 100%; min-width: 18rem;
    box-shadow: 0 4px 12px rgba(0,0,0,0.35);
  }
  .bl-option {
    display: block; width: 100%; background: none; border: none; text-align: left;
    color: var(--text); font-size: 0.83rem; padding: 0.28rem 0.65rem; cursor: pointer;
  }
  .bl-option:hover { background: var(--surface2); }
  .bl-more { font-size: 0.72rem; color: var(--text3); padding: 0.25rem 0.65rem; font-style: italic; }

  .bl-cluster-badge {
    font-size: 0.78rem; color: var(--text2); font-weight: 500;
    background: var(--surface2); border: 1px solid var(--border); border-radius: 4px;
    padding: 0.15rem 0.5rem;
  }
  .bl-cluster-of { color: var(--text3); margin-left: 0.25rem; }

  /* Depth control */
  .bl-depth-bar {
    display: flex; align-items: center; gap: 0.3rem; flex-wrap: wrap;
    margin-bottom: 0.75rem; font-size: 0.78rem;
  }
  .bl-depth-label { color: var(--text3); margin-right: 0.15rem; }
  .bl-depth-btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 4px;
    color: var(--text2); cursor: pointer; font-size: 0.75rem; padding: 0.15rem 0.45rem;
    transition: all 0.12s;
  }
  .bl-depth-btn:hover  { color: var(--text); border-color: var(--text3); }
  .bl-depth-btn.active { background: var(--blue-d); border-color: var(--blue); color: #fff; }
  .bl-depth-note { color: var(--text3); margin-left: 0.35rem; }

  /* Excluded items bar */
  .bl-excluded-bar {
    display: flex; align-items: center; gap: 0.35rem; flex-wrap: wrap;
    margin-bottom: 0.75rem; font-size: 0.78rem;
  }
  .bl-excluded-label { color: var(--text3); }
  .bl-excluded-tag {
    display: inline-flex; align-items: center; gap: 0.25rem;
    background: rgba(239, 68, 68, 0.08); border: 1px solid rgba(239, 68, 68, 0.3);
    border-radius: 4px; color: var(--text2); cursor: pointer;
    font-size: 0.75rem; padding: 0.15rem 0.5rem; transition: all 0.12s;
  }
  .bl-excluded-tag:hover { background: rgba(239, 68, 68, 0.15); color: var(--text); }
  .bl-excluded-restore { color: var(--text3); font-size: 0.7rem; }

  /* Totals panel */
  .bl-totals {
    background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
    padding: 0.75rem 1rem; margin-bottom: 1rem;
  }
  .bl-totals-header { display: flex; align-items: baseline; gap: 0.6rem; margin-bottom: 0.6rem; }
  .bl-totals-title  { font-size: 0.88rem; font-weight: 600; color: var(--text2); }
  .bl-totals-hint   { font-size: 0.72rem; color: var(--text3); font-style: italic; }
  .bl-totals-list {
    list-style: none; margin: 0; padding: 0;
    display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 0.18rem 1rem;
  }
  .bl-total-row {
    display: flex; align-items: baseline; gap: 0.4rem;
    font-size: 0.82rem; padding: 0.1rem 0.25rem; border-radius: 3px;
  }
  .bl-total-row.is-target { background: rgba(245, 158, 11, 0.1); }
  .bl-total-qty  { color: var(--text3); font-size: 0.78rem; min-width: 2.5rem; text-align: right; font-weight: 600; }
  .bl-total-name { color: var(--text2); }
  .bl-total-row.is-target .bl-total-name { color: var(--amber); }
  .bl-total-count { font-size: 0.68rem; color: var(--text3); margin-left: auto; }

  /* Recipe tree */
  .bl-tree { display: flex; flex-direction: column; gap: 0.5rem; }

  .bl-group { border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
  .bl-group-summary {
    display: flex; align-items: center; gap: 0.6rem;
    padding: 0.5rem 0.85rem; cursor: pointer; user-select: none;
    background: var(--surface2); list-style: none;
  }
  .bl-group-summary::-webkit-details-marker { display: none; }
  .bl-group-summary::before {
    content: '▶'; font-size: 0.6rem; color: var(--text3);
    transition: transform 0.15s; flex-shrink: 0;
  }
  details[open] .bl-group-summary::before { transform: rotate(90deg); }
  .bl-group-label { font-size: 0.83rem; font-weight: 600; color: var(--text2); }
  .bl-group-count {
    font-size: 0.72rem; background: var(--border); color: var(--text3);
    border-radius: 10px; padding: 0.05rem 0.45rem; margin-left: auto;
  }

  .bl-group-cards {
    display: flex; flex-direction: column; gap: 0.5rem;
    padding: 0.6rem 0.75rem;
    background: var(--bg);
  }

  .bl-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 6px;
    padding: 0.6rem 0.85rem;
  }
  .bl-card-header {
    display: flex; align-items: baseline; gap: 0.5rem; margin-bottom: 0.4rem;
    flex-wrap: wrap;
  }
  .bl-item-name { font-weight: 600; font-size: 0.9rem; color: var(--text); }
  .bl-arrow     { color: var(--text3); }
  .bl-contents  { font-size: 0.83rem; color: var(--text2); flex: 1; }

  .bl-exclude-btn {
    background: none; border: none; color: var(--text3); cursor: pointer;
    font-size: 0.7rem; padding: 0.1rem 0.25rem; border-radius: 3px;
    line-height: 1; transition: color 0.12s, background 0.12s; margin-left: auto;
  }
  .bl-exclude-btn:hover { color: var(--red); background: rgba(239, 68, 68, 0.1); }

  .bl-ingredients { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 0.15rem; }
  .bl-ing-row {
    display: flex; align-items: baseline; gap: 0.45rem;
    font-size: 0.81rem; padding: 0.15rem 0.35rem; border-radius: 3px;
    border: 1px solid transparent;
  }
  .bl-ing-row.is-target {
    background: rgba(245, 158, 11, 0.1); border-color: rgba(245, 158, 11, 0.25);
  }
  .bl-ing-row.is-via {
    background: rgba(59, 130, 246, 0.08); border-color: rgba(59, 130, 246, 0.25);
  }
  .bl-ing-row.is-shared {
    background: rgba(59, 130, 246, 0.04);
  }
  .bl-ing-qty  { color: var(--text3); font-size: 0.75rem; min-width: 2rem; text-align: right; }
  .bl-ing-name { color: var(--text2); }
  .bl-ing-row.is-target .bl-ing-name { color: var(--amber); font-weight: 500; }
  .bl-ing-row.is-via    .bl-ing-name { color: var(--blue);  font-weight: 500; }
  .bl-ing-row.is-shared .bl-ing-name { color: var(--text); }
</style>
