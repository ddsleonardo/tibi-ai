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
  <h1>tibi-ai · Videos</h1>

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
  .container { padding: 1.5rem; font-family: sans-serif; }
  h1 { margin-bottom: 1rem; }
  table { border-collapse: collapse; width: 100%; }
  th, td { border: 1px solid #e5e7eb; padding: 0.4rem 0.6rem; text-align: left; font-size: 0.85rem; }
  th { background: #f3f4f6; font-weight: 600; }
  .step-col { min-width: 5rem; text-align: center; }
  .step-cell { text-align: center; }
  .name-cell { max-width: 18rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .link-btn { background: none; border: none; cursor: pointer; color: #2563eb; text-decoration: underline; font-size: 0.85rem; padding: 0; }
  .error { color: #ef4444; }
</style>
