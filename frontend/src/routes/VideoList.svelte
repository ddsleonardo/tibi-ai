<script lang="ts" context="module">
  import type { HuntSummary, VideoRecord } from '../lib/api'

  // Outlives the component, so coming back from a video shows the same list,
  // filtered the same way and scrolled to the same place.
  type Show = 'all' | 'analysed' | 'pending'
  type Sort = 'newest' | 'oldest' | 'longest' | 'damage'
  const saved = {
    videos: [] as VideoRecord[],
    steps: [] as string[],
    summaries: {} as Record<string, HuntSummary>,
    query: '', show: 'all' as Show, sort: 'newest' as Sort, scrollY: 0,
  }
</script>

<script lang="ts">
  import { onMount, onDestroy, tick } from 'svelte'
  import { api, type TaskSnapshot } from '../lib/api'
  import { live } from '../lib/live'
  import { loadSprites } from '../lib/sprites'
  import { isAnalysed } from '../lib/steps'
  import { monthLabel, recordedAt, videoTitle } from '../lib/videoInfo'
  import VideoCard from '../lib/VideoCard.svelte'
  import VideoRow from '../lib/VideoRow.svelte'

  let { videos, steps, summaries, query, show, sort } = saved
  // Kept in the browser: how you like the list is a habit, not a passing filter.
  let layout: 'cards' | 'list' = localStorage.getItem('recordings-layout') === 'list' ? 'list' : 'cards'
  $: localStorage.setItem('recordings-layout', layout)

  let running: Record<string, TaskSnapshot> = {}
  $: running = Object.fromEntries($live.tasks.filter((t) => t.status === 'running').map((t) => [t.video, t]))
  let loaded = videos.length > 0
  let error = ''
  let timer: ReturnType<typeof setInterval>

  $: Object.assign(saved, { videos, steps, summaries, query, show, sort })

  const stem = (v: VideoRecord) => v.name.replace(/\.[^.]+$/, '')
  const time = (v: VideoRecord) => recordedAt(v.name)?.date.getTime() ?? 0

  $: words = query.toLowerCase().split(/\s+/).filter(Boolean)
  $: matching = videos.filter((v) => {
    const s = summaries[stem(v)]
    const text = [v.name, videoTitle(v), monthLabel(v.name), v.party, v.level ?? '', ...v.tags, v.notes,
                  ...(s?.creatures ?? []).map((c) => c.name), ...(s?.players ?? []).map((p) => p.name),
                 ].join(' ').toLowerCase()
    return words.every((w) => text.includes(w))
  })
  $: analysed = matching.filter((v) => isAnalysed(v.status))
  $: pending  = matching.filter((v) => !isAnalysed(v.status))
  $: filters = [
    { key: 'all' as Show,      label: 'All',          count: matching.length },
    { key: 'analysed' as Show, label: 'Analysed',     count: analysed.length },
    { key: 'pending' as Show,  label: 'Not analysed', count: pending.length },
  ]

  $: compare = {
    newest:  (a: VideoRecord, b: VideoRecord) => time(b) - time(a),
    oldest:  (a: VideoRecord, b: VideoRecord) => (time(a) || Infinity) - (time(b) || Infinity) || 0,
    longest: (a: VideoRecord, b: VideoRecord) => (b.media.duration_s ?? 0) - (a.media.duration_s ?? 0),
    damage:  (a: VideoRecord, b: VideoRecord) =>
      (summaries[stem(b)]?.damage ?? -1) - (summaries[stem(a)]?.damage ?? -1),
  }[sort]
  $: shown = [...(show === 'analysed' ? analysed : show === 'pending' ? pending : matching)].sort(compare)

  // Months only mean something while the list is in date order.
  $: groups = (() => {
    if (sort !== 'newest' && sort !== 'oldest') return [{ title: '', videos: shown }]
    const out: { title: string; videos: VideoRecord[] }[] = []
    for (const v of shown) {
      const title = monthLabel(v.name)
      if (out.at(-1)?.title !== title) out.push({ title, videos: [] })
      out.at(-1)!.videos.push(v)
    }
    return out
  })()

  $: hours = videos.reduce((t, v) => t + (v.media.duration_s ?? 0), 0) / 3600

  async function load() {
    try {
      const [v, st, su] = await Promise.all([api.videos(), api.steps(), api.summaries()])
      videos = v; steps = st; summaries = su
      error = ''
      loadSprites(Object.values(su).flatMap((s) => s.creatures.slice(0, 3).map((c) => c.name)))
    } catch (e: unknown) {
      error = `Could not load the recordings. ${e instanceof Error ? e.message : e}`
    } finally {
      loaded = true
    }
  }

  onMount(async () => {
    load()
    timer = setInterval(load, 5000)
    await tick()
    window.scrollTo(0, saved.scrollY)
  })
  onDestroy(() => clearInterval(timer))
</script>

<svelte:window on:scroll={() => (saved.scrollY = window.scrollY)} />

<main>
  <div class="head">
    <div>
      <h1>Recordings</h1>
      {#if videos.length}
        <p class="sub">
          {videos.length} recordings · {videos.filter((v) => isAnalysed(v.status)).length} analysed · {hours.toFixed(0)} hours
        </p>
      {/if}
    </div>
    <div class="tools">
      <input type="search" placeholder="Search place, creature, tag…" aria-label="Search recordings" bind:value={query} />
      <div class="filters" role="group" aria-label="Filter">
        {#each filters as f (f.key)}
          <button class:active={show === f.key} aria-pressed={show === f.key} on:click={() => (show = f.key)}>
            {f.label} <span>{f.count}</span>
          </button>
        {/each}
      </div>
      <select aria-label="Sort by" bind:value={sort}>
        <option value="newest">Newest first</option>
        <option value="oldest">Oldest first</option>
        <option value="longest">Longest</option>
        <option value="damage">Most damage</option>
      </select>
      <div class="filters" role="group" aria-label="Layout">
        <button class:active={layout === 'cards'} aria-pressed={layout === 'cards'} on:click={() => (layout = 'cards')}>Cards</button>
        <button class:active={layout === 'list'} aria-pressed={layout === 'list'} on:click={() => (layout = 'list')}>List</button>
      </div>
    </div>
  </div>

  {#if error}<p class="error" role="alert">{error}</p>{/if}

  {#if !loaded}
    <div class="grid" aria-label="Loading recordings">
      {#each Array(8) as _}<div class="skeleton"></div>{/each}
    </div>
  {:else if !videos.length && !error}
    <p class="empty">No recordings yet. Put a video in the <code>videos/</code> folder and it will show up here.</p>
  {:else if !shown.length && !error}
    <p class="empty">
      No recordings match.
      <button on:click={() => { query = ''; show = 'all' }}>Clear filters</button>
    </p>
  {/if}

  {#each groups as g (g.title)}
    <section>
      {#if g.title && g.videos.length}<h2>{g.title}</h2>{/if}
      {#if g.videos.length}
        <div class={layout === 'list' ? 'rows' : 'grid'}>
          {#each g.videos as v (v.name)}
            <svelte:component this={layout === 'list' ? VideoRow : VideoCard}
              video={v} {steps} summary={summaries[stem(v)]} running={running[v.name]} />
          {/each}
        </div>
      {/if}
    </section>
  {/each}
</main>

<style>
  main { max-width: var(--page); margin: 0 auto; padding: 1.75rem 2rem 5rem; }
  .head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 1rem 2rem; margin-bottom: 1.5rem; }
  h1 { margin: 0; font-size: 1.7rem; font-weight: 700; letter-spacing: -0.02em; line-height: 1.2; }
  .sub { margin: 0.25rem 0 0; color: var(--text2); font-size: 0.88rem; }

  .tools { display: flex; flex-wrap: wrap; gap: 0.6rem; }
  input, select {
    height: 2.25rem; padding: 0 0.75rem; font-size: 0.86rem; color: var(--text);
    background: var(--surface); border: 1px solid var(--border2); border-radius: 7px;
  }
  input { width: 18rem; max-width: 100%; }
  input::placeholder { color: var(--text3); }
  .filters { display: flex; height: 2.25rem; border: 1px solid var(--border2); border-radius: 7px; overflow: hidden; }
  .filters button { background: var(--surface); border: none; color: var(--text2); cursor: pointer; font-size: 0.84rem; padding: 0 0.8rem; white-space: nowrap; }
  .filters button:focus-visible { outline-offset: -2px; }
  .filters button + button { border-left: 1px solid var(--border2); }
  .filters button:hover  { color: var(--text); }
  .filters button.active { background: var(--gold); color: var(--on-gold); font-weight: 600; }
  .filters span { opacity: 0.75; font-variant-numeric: tabular-nums; }

  section { margin-bottom: 2rem; }
  h2 { margin: 0 0 0.75rem; font-size: 1rem; font-weight: 600; color: var(--text2); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(17.5rem, 100%), 1fr)); gap: 1.1rem; }
  .rows { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
  .rows > :global(* + *) { border-top: 1px solid var(--border); }

  .skeleton { height: 19rem; border-radius: 10px; background: var(--surface); animation: pulse 1.4s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: 0.5; } }

  .empty { padding: 4rem 0; text-align: center; color: var(--text2); }
  .empty button { background: none; border: none; color: var(--gold); cursor: pointer; font-size: inherit; text-decoration: underline; }
  .error { color: #fca5a5; background: rgba(239, 68, 68, 0.12); border-radius: 7px; padding: 0.6rem 0.9rem; font-size: 0.86rem; }
  @media (max-width: 600px) { main { padding: 1.25rem 1rem 5rem; } .tools, input { width: 100%; } }
</style>
