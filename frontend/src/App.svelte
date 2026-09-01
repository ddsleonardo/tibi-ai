<script lang="ts">
  import VideoList from './routes/VideoList.svelte'
  import VideoDetail from './routes/VideoDetail.svelte'
  import BazaarLookup from './routes/BazaarLookup.svelte'
  import HuntPlanner from './routes/HuntPlanner.svelte'
  import TaskManager from './lib/TaskManager.svelte'

  type View = 'videos' | 'hunt' | 'bazaar'
  let view: View = 'videos'
  let selected: string | null = null

  function switchView(v: View) {
    view = v
    selected = null
  }
</script>

<nav class="app-nav">
  <button
    class="nav-btn"
    class:active={view === 'videos'}
    on:click={() => switchView('videos')}
  >Videos</button>
  <button
    class="nav-btn"
    class:active={view === 'hunt'}
    on:click={() => switchView('hunt')}
  >Hunt Planner</button>
  <button
    class="nav-btn"
    class:active={view === 'bazaar'}
    on:click={() => switchView('bazaar')}
  >FF12 Bazaar</button>
</nav>

{#if view === 'hunt'}
  <HuntPlanner />
{:else if view === 'bazaar'}
  <BazaarLookup />
{:else if selected}
  <VideoDetail name={selected} onBack={() => (selected = null)} />
{:else}
  <VideoList onSelect={(name) => (selected = name)} />
{/if}

<TaskManager />

<style>
  .app-nav {
    display: flex;
    gap: 0.25rem;
    padding: 0.5rem 1rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
  }
  .nav-btn {
    background: var(--surface2);
    border: 1px solid var(--border2);
    border-radius: 5px;
    color: var(--text2);
    cursor: pointer;
    font-size: 0.82rem;
    font-weight: 500;
    padding: 0.25rem 0.75rem;
    transition: color 0.15s, border-color 0.15s, background 0.15s;
  }
  .nav-btn:hover  { color: var(--text); border-color: var(--text3); }
  .nav-btn.active { background: var(--blue-d); border-color: var(--blue); color: var(--text); }
</style>
