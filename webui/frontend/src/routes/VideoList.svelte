<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type VideoRecord } from '../lib/api'
  import StatusBadge from '../lib/StatusBadge.svelte'

  export let onSelect: (name: string) => void

  let videos: VideoRecord[] = []
  let steps: string[] = []
  let error = ''
  let expandedRow: string | null = null
  let editDraft: Partial<VideoRecord> = {}
  let saving = false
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

  function toggleExpand(name: string, v: VideoRecord) {
    if (expandedRow === name) {
      expandedRow = null
    } else {
      expandedRow = name
      editDraft = { dungeon: v.dungeon, party: v.party, level: v.level, tags: [...v.tags], notes: v.notes }
    }
  }

  async function save(name: string) {
    saving = true
    try {
      const patch: Record<string, unknown> = { ...editDraft }
      if (typeof patch.tags === 'string') {
        patch.tags = (patch.tags as string).split(',').map((t: string) => t.trim()).filter(Boolean)
      }
      await api.updateTags(name, patch as Parameters<typeof api.updateTags>[1])
      expandedRow = null
      await load()
    } catch (e: unknown) {
      error = String(e)
    } finally {
      saving = false
    }
  }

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
        <th></th>
      </tr>
    </thead>
    <tbody>
      {#each videos as v}
        <tr class="video-row" class:expanded={expandedRow === v.name}>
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
          <td>
            <button class="edit-btn" on:click={() => toggleExpand(v.name, v)}>
              {expandedRow === v.name ? '▲' : '▼'}
            </button>
          </td>
        </tr>
        {#if expandedRow === v.name}
          <tr class="edit-row">
            <td colspan={5 + steps.length + 1}>
              <div class="edit-form">
                <label>Dungeon <input bind:value={editDraft.dungeon} /></label>
                <label>Party
                  <select bind:value={editDraft.party}>
                    <option value="">—</option>
                    <option value="solo">solo</option>
                    <option value="duo">duo</option>
                    <option value="team">team</option>
                  </select>
                </label>
                <label>Level <input type="number" bind:value={editDraft.level} /></label>
                <label>Tags (comma-sep) <input bind:value={editDraft.tags} /></label>
                <label>Notes <input bind:value={editDraft.notes} /></label>
                <div class="form-actions">
                  <button on:click={() => save(v.name)} disabled={saving}>
                    {saving ? 'Saving…' : 'Save'}
                  </button>
                  <button on:click={() => (expandedRow = null)}>Cancel</button>
                </div>
              </div>
            </td>
          </tr>
        {/if}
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
  .edit-btn { background: none; border: none; cursor: pointer; font-size: 0.75rem; color: #6b7280; }
  .edit-row td { background: #f9fafb; }
  .edit-form { display: flex; flex-wrap: wrap; gap: 0.75rem; padding: 0.5rem 0; }
  label { display: flex; flex-direction: column; gap: 0.2rem; font-size: 0.8rem; }
  input, select { border: 1px solid #d1d5db; border-radius: 4px; padding: 0.25rem 0.4rem; font-size: 0.85rem; }
  .form-actions { display: flex; align-items: flex-end; gap: 0.5rem; }
  button:disabled { opacity: 0.6; }
  .error { color: #ef4444; }
</style>
