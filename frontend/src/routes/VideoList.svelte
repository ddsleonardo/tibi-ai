<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type VideoRecord } from '../lib/api'
  import StatusBadge from '../lib/StatusBadge.svelte'

  export let onSelect: (name: string) => void

  let videos: VideoRecord[] = []
  let steps: string[] = []
  let error = ''
  let timer: ReturnType<typeof setInterval>

  async function load() {
    try {
      ;[videos, steps] = await Promise.all([api.videos(), api.steps()])
    } catch (e: unknown) {
      error = String(e)
    }
  }

  onMount(() => {
    load()
    timer = setInterval(load, 5000)
  })
  onDestroy(() => clearInterval(timer))

  function tagsDisplay(tags: string[]) {
    return tags.join(', ')
  }
</script>

<div class="container">
  <h1>tibi<span class="dim">·</span>ai</h1>

  {#if error}
    <p class="error">{error}</p>
  {/if}

  <table>
    <thead>
      <tr>
        <th>Filename</th>
        <th>Dungeon</th>
        <th>Party</th>
        <th>Level</th>
        <th>Tags</th>
        {#each steps as step}
          <th class="step-col" title={step}>{step.replace('_', ' ')}</th>
        {/each}
      </tr>
    </thead>
    <tbody>
      {#each videos as v}
        <tr class="video-row">
          <td class="name-cell">
            <button class="link-btn" on:click={() => onSelect(v.name)}>{v.name}</button>
          </td>
          <td>{v.dungeon || '—'}</td>
          <td>{v.party || '—'}</td>
          <td>{v.level ?? '—'}</td>
          <td>{tagsDisplay(v.tags) || '—'}</td>
          {#each steps as step}
            <td class="step-cell">
              <StatusBadge status={v.status[step] ?? 'not_started'} {step} />
            </td>
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
</div>

<style>
  .container { padding: 1.75rem 2rem; }
  h1 { margin: 0 0 1.25rem; font-size: 1.4rem; font-weight: 700; color: var(--text);
       letter-spacing: -0.02em; }
  .dim { color: var(--text3); margin: 0 0.1em; }

  table { border-collapse: collapse; width: 100%; font-size: 0.85rem; }

  thead tr { border-bottom: 2px solid var(--border2); }
  th { padding: 0.55rem 0.7rem; text-align: left; font-size: 0.72rem; font-weight: 600;
       text-transform: uppercase; letter-spacing: 0.06em; color: var(--text3);
       background: transparent; white-space: nowrap; }

  tbody tr { border-bottom: 1px solid var(--border); transition: background 0.1s; }
  tbody tr:hover { background: var(--surface); }

  td { padding: 0.5rem 0.7rem; color: var(--text2); vertical-align: middle; }
  td:first-child { color: var(--text); }

  .step-col { min-width: 4.5rem; text-align: center; }
  .step-cell { text-align: center; }
  .name-cell { max-width: 22rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

  .link-btn { background: none; border: none; cursor: pointer; color: var(--blue);
              font-size: 0.85rem; padding: 0; font-weight: 500;
              text-decoration: none; transition: color 0.1s; }
  .link-btn:hover { color: #93c5fd; text-decoration: underline; }

  .error { color: var(--red); font-size: 0.85rem; }
</style>
