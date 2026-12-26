<script lang="ts">
  import VideoList from './routes/VideoList.svelte'
  import VideoDetail from './routes/VideoDetail.svelte'
  import BazaarLookup from './routes/BazaarLookup.svelte'
  import HuntPlanner from './routes/HuntPlanner.svelte'
  import TaskManager from './lib/TaskManager.svelte'

  // The page lives in the URL hash, so refresh and the back button work:
  //   #/  ·  #/videos/<name>[/<section>]  ·  #/hunt[/<preset>]  ·  #/bazaar
  let hash = location.hash
  $: [page, video, section] = parse(hash)

  function parse(h: string): [string, string, string] {
    const [p = '', v = '', s = ''] = h.replace(/^#\/?/, '').split('/')
    try {
      return [p || 'videos', decodeURIComponent(v), s]
    } catch {
      return ['videos', '', '']   // hand-edited into invalid escapes
    }
  }

  const LINKS = [
    { page: 'videos', href: '#/',       label: 'Recordings' },
    { page: 'hunt',   href: '#/hunt',   label: 'Hunt Planner' },
    { page: 'bazaar', href: '#/bazaar', label: 'FF12 Bazaar' },
  ]
</script>

<svelte:window on:hashchange={() => (hash = location.hash)} />

<header class="app-nav">
  <a class="brand" href="#/">tibi<span>·</span>ai</a>
  <nav>
    {#each LINKS as l (l.page)}
      <a class="nav-link" href={l.href} class:active={page === l.page}
         aria-current={page === l.page ? 'page' : undefined}>{l.label}</a>
    {/each}
  </nav>
</header>

{#if page === 'hunt'}
  {#key video}<HuntPlanner preset={video} />{/key}
{:else if page === 'bazaar'}
  <BazaarLookup />
{:else if video}
  {#key video}
    <VideoDetail name={video} {section} />
  {/key}
{:else}
  <VideoList />
{/if}

<TaskManager />

<style>
  .app-nav {
    position: sticky; top: 0; z-index: 200;
    display: flex; align-items: center; gap: 1.75rem;
    height: 3.25rem; padding: 0 max(2rem, calc((100% - var(--page)) / 2 + 2rem));
    border-bottom: 1px solid var(--border);
    background: var(--bg);
  }
  .brand { color: var(--text); text-decoration: none; font-weight: 700; font-size: 1.1rem; letter-spacing: -0.02em; }
  .brand span { color: var(--gold); }
  nav { display: flex; gap: 1.25rem; height: 100%; }
  .nav-link {
    display: flex; align-items: center;
    color: var(--text2); text-decoration: none; font-size: 0.88rem; font-weight: 500;
    border-bottom: 2px solid transparent; border-top: 2px solid transparent;
    white-space: nowrap; transition: color 0.15s;
  }
  .nav-link:hover  { color: var(--text); }
  .nav-link.active { color: var(--text); border-bottom-color: var(--gold); }
  @media (max-width: 600px) { .app-nav { padding: 0 1rem; gap: 1rem; } nav { gap: 0.9rem; } }
</style>
