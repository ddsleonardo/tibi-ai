<script lang="ts">
  import { api, type GlyphMatchItem } from './api'

  export let name: string
  export let matched: GlyphMatchItem[]
  export let initialBlacklisted: string[]
  export let onSaved: () => void

  let blacklisted = new Set<string>(initialBlacklisted)
  let saving = false
  let saved = false
  let filterQuery = ''

  $: filteredMatched = filterQuery.trim()
    ? matched.filter(m => m.phrase.toLowerCase().includes(filterQuery.toLowerCase()))
    : matched

  function toggle(phrase: string) {
    const next = new Set(blacklisted)
    if (next.has(phrase)) next.delete(phrase)
    else next.add(phrase)
    blacklisted = next
  }

  async function saveBlacklist() {
    saving = true
    try {
      await api.putGlyphBlacklist(name, [...blacklisted])
      saved = true
      setTimeout(() => { saved = false }, 2000)
      onSaved()
    } catch (e) {
      console.error(e)
    } finally {
      saving = false
    }
  }
</script>

<div class="glyph-filter">
  <div class="gf-header">
    <span class="gf-title">Glyph Filter</span>
    <span class="gf-hint">
      {matched.length} glyph{matched.length !== 1 ? 's' : ''} matched at ≥90% in sample frames, ranked by score.
      High scores (green) are likely genuine. Click to blacklist false positives.
    </span>
    <input
      class="gf-search"
      type="text"
      placeholder="Filter…"
      bind:value={filterQuery}
    />
    <button
      class="btn-save"
      class:btn-saved={saved}
      on:click={saveBlacklist}
      disabled={saving}
    >
      {saved ? '✓ Saved' : saving ? 'Saving…' : 'Save blacklist'}
    </button>
  </div>

  <div class="gf-grid">
    {#each filteredMatched as item}
      {@const isBlacklisted = blacklisted.has(item.phrase)}
      {@const pct = Math.round(item.score * 100)}
      <button
        class="gf-chip"
        class:gf-chip-blacklisted={isBlacklisted}
        on:click={() => toggle(item.phrase)}
        title={`${isBlacklisted ? 'Blacklisted — click to allow' : 'Click to blacklist'} (best match: ${pct}%)`}
        type="button"
      >
        {#if item.image_url}
          <img class="gf-img" src={item.image_url} alt={item.phrase} draggable="false" />
        {/if}
        <span class="gf-label">{item.phrase}</span>
        <span class="gf-score" class:gf-score-high={item.score >= 0.90}>{pct}%</span>
        {#if isBlacklisted}
          <span class="gf-banned" aria-hidden="true">✕</span>
        {/if}
      </button>
    {/each}
    {#if filteredMatched.length === 0}
      <span class="gf-empty">No glyphs match "{filterQuery}"</span>
    {/if}
  </div>

  {#if blacklisted.size > 0}
    <p class="gf-summary">
      {blacklisted.size} glyph{blacklisted.size !== 1 ? 's' : ''} blacklisted:
      <span class="gf-blacklist-list">{[...blacklisted].sort().join(', ')}</span>
    </p>
  {:else}
    <p class="gf-summary gf-summary-none">No glyphs blacklisted — all will be used during OCR.</p>
  {/if}
</div>

<style>
  .glyph-filter { display: flex; flex-direction: column; gap: 0.65rem; }

  .gf-header {
    display: flex; align-items: center; gap: 0.65rem; flex-wrap: wrap;
  }
  .gf-title {
    font-size: 0.82rem; font-weight: 600; color: var(--text2); white-space: nowrap;
  }
  .gf-hint {
    font-size: 0.74rem; color: var(--text3); flex: 1; min-width: 12rem;
  }
  .gf-search {
    background: var(--surface2); border: 1px solid var(--border2);
    border-radius: 5px; color: var(--text); font-size: 0.78rem;
    padding: 0.22rem 0.5rem; width: 7rem;
  }
  .gf-search:focus { outline: 2px solid var(--blue); outline-offset: -1px; }

  .btn-save {
    background: var(--blue); color: #fff; border: none; border-radius: 5px;
    padding: 0.22rem 0.75rem; font-size: 0.78rem; cursor: pointer; font-weight: 500;
    transition: background 0.15s; white-space: nowrap;
  }
  .btn-save:hover:not(:disabled) { opacity: 0.88; }
  .btn-save:disabled { opacity: 0.6; cursor: default; }
  .btn-saved { background: var(--green); }

  .gf-grid {
    display: flex; flex-wrap: wrap; gap: 0.4rem;
    background: var(--bg); border: 1px solid var(--border);
    border-radius: 6px; padding: 0.55rem;
    max-height: 300px; overflow-y: auto;
  }

  .gf-chip {
    display: flex; flex-direction: column; align-items: center; gap: 0.2rem;
    background: var(--surface2); border: 2px solid var(--border);
    border-radius: 6px; padding: 0.3rem 0.45rem;
    cursor: pointer; transition: border-color 0.12s, background 0.12s;
    position: relative;
  }
  .gf-chip:hover { border-color: var(--border2); background: var(--border); }
  .gf-chip-blacklisted {
    border-color: rgba(239,68,68,0.6);
    background: rgba(239,68,68,0.1);
  }
  .gf-chip-blacklisted:hover { border-color: rgba(239,68,68,0.8); }

  .gf-img {
    image-rendering: pixelated;
    height: 44px;
    width: auto;
    display: block;
    background: #000;
    border-radius: 2px;
    min-width: 16px;
  }

  .gf-label {
    font-family: 'Cascadia Code', 'Fira Mono', monospace;
    font-size: 0.65rem; color: var(--text2); white-space: nowrap;
  }
  .gf-chip-blacklisted .gf-label { color: #f87171; }

  .gf-score {
    font-size: 0.6rem; color: var(--text3); font-variant-numeric: tabular-nums;
    line-height: 1;
  }
  .gf-score-high { color: #4ade80; }
  .gf-chip-blacklisted .gf-score { color: rgba(248,113,113,0.6); }

  .gf-banned {
    position: absolute; top: 2px; right: 4px;
    font-size: 0.6rem; color: #f87171; font-weight: 700; line-height: 1;
  }

  .gf-empty {
    font-size: 0.78rem; color: var(--text3); font-style: italic; padding: 0.25rem;
  }

  .gf-summary {
    font-size: 0.74rem; color: var(--text3); margin: 0;
  }
  .gf-summary-none { font-style: italic; }
  .gf-blacklist-list { color: #f87171; }
</style>
