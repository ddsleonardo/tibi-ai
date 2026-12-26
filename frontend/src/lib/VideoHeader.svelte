<script lang="ts">
  import { api, type VideoRecord } from './api'
  import { clock, dateLabel, fileSize, videoTitle } from './videoInfo'

  export let video: VideoRecord
  export let analysed: boolean
  export let reportHref: string
  export let onSaved: () => void

  let noImage = false
  let draft: { dungeon: string; party: string; level: number | null; tags: string[]; notes: string } | null = null
  let newTag = ''
  let saving = false
  let error = ''

  $: title = videoTitle(video)
  $: date  = dateLabel(video.name)
  $: media = video.media
  $: facts = [
    date !== title ? date : '',
    media.duration_s != null ? clock(media.duration_s) : '',
    media.width ? `${media.width} × ${media.height}` : '',
    fileSize(media.size_bytes),
  ].filter(Boolean)
  $: chips = [video.party, video.level != null ? `Level ${video.level}` : '', ...video.tags].filter(Boolean)

  function edit() {
    const { dungeon, party, level, tags, notes } = video
    draft = { dungeon, party, level, tags: [...tags], notes }
    newTag = ''
    error = ''
  }

  function addTag() {
    const t = newTag.trim()
    if (t && draft && !draft.tags.includes(t)) draft.tags = [...draft.tags, t]
    newTag = ''
  }

  function removeTag(i: number) {
    if (draft) draft.tags = draft.tags.filter((_, j) => j !== i)
  }

  function onTagKey(e: KeyboardEvent) {
    if (e.key === 'Enter') { e.preventDefault(); addTag() }
    if (e.key === 'Backspace' && newTag === '' && draft?.tags.length) removeTag(draft.tags.length - 1)
  }

  async function save() {
    if (!draft) return
    addTag()   // keep a tag that was typed but not entered
    saving = true
    error = ''
    try {
      await api.updateTags(video.name, draft)
      draft = null
      onSaved()
    } catch (e: unknown) {
      error = `Could not save. ${e instanceof Error ? e.message : e}`
    } finally {
      saving = false
    }
  }
</script>

<div class="header">
  <div class="shot">
    {#if noImage}
      <span>No preview</span>
    {:else}
      <img src={api.thumbnailUrl(video.name, 'game')} alt="The game halfway through the recording" on:error={() => (noImage = true)} />
    {/if}
  </div>

  <div class="info">
    {#if draft}
      <form on:submit|preventDefault={save}>
        <label class="wide">Place<input bind:value={draft.dungeon} placeholder="Where was this hunt?" /></label>
        <label>Party
          <select bind:value={draft.party}>
            <option value="">Not set</option>
            <option value="solo">Solo</option>
            <option value="duo">Duo</option>
            <option value="team">Team</option>
          </select>
        </label>
        <label>Level<input type="number" min="1" bind:value={draft.level} /></label>
        <div class="field wide">
          <label for="new-tag">Tags</label>
          <div class="tag-box">
            {#each draft.tags as tag, i (tag)}
              <span class="tag">{tag}<button type="button" aria-label="Remove {tag}" on:click={() => removeTag(i)}>×</button></span>
            {/each}
            <input id="new-tag" bind:value={newTag} placeholder="Add a tag, press Enter" on:keydown={onTagKey} />
          </div>
        </div>
        <label class="wide">Notes<input bind:value={draft.notes} /></label>
        {#if error}<p class="error wide" role="alert">{error}</p>{/if}
        <div class="actions wide">
          <button class="primary" type="submit" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
          <button class="secondary" type="button" on:click={() => (draft = null)}>Cancel</button>
        </div>
      </form>
    {:else}
      <h1>{title}</h1>
      <p class="facts">{facts.join(' · ')}</p>
      {#if chips.length}<div class="chips">{#each chips as c}<span>{c}</span>{/each}</div>{/if}
      {#if video.notes}<p class="notes">{video.notes}</p>{/if}
      <p class="file">{video.name}</p>
      <div class="actions">
        {#if analysed}<a class="primary" href={reportHref}>Open battle report</a>{/if}
        <button class="secondary" on:click={edit}>Edit details</button>
      </div>
    {/if}
  </div>
</div>

<style>
  .header { display: grid; grid-template-columns: minmax(0, 24rem) minmax(0, 1fr); gap: 1.75rem; align-items: stretch; }
  .shot { align-self: start; aspect-ratio: 15 / 11; border-radius: 10px; overflow: hidden; background: var(--surface2); display: grid; place-items: center; color: var(--text3); font-size: 0.85rem; }
  .shot img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .info { display: flex; flex-direction: column; min-width: 0; }

  h1 { margin: 0; font-size: 2rem; font-weight: 700; letter-spacing: -0.02em; line-height: 1.15; text-wrap: balance; }
  .facts { margin: 0.4rem 0 0; color: var(--text2); font-size: 0.92rem; }
  .chips { display: flex; flex-wrap: wrap; gap: 0.35rem; margin-top: 0.8rem; }
  .chips span { background: var(--surface2); color: var(--text2); border-radius: 5px; padding: 0.1rem 0.55rem; font-size: 0.8rem; }
  .notes { margin: 0.9rem 0 0; font-size: 0.92rem; max-width: 65ch; }
  .file { margin: 0.9rem 0 0; font-size: 0.78rem; color: var(--text3); overflow-wrap: anywhere; }
  .actions { display: flex; gap: 0.6rem; }
  .info > .actions { margin-top: auto; padding-top: 1.1rem; }

  .primary, .secondary { border-radius: 7px; padding: 0.5rem 1.1rem; font-size: 0.9rem; font-weight: 600; cursor: pointer; text-decoration: none; white-space: nowrap; }
  .primary { background: var(--gold); color: var(--on-gold); border: 1px solid var(--gold); }
  .primary:hover:not(:disabled) { background: var(--gold-h); }
  .primary:disabled { opacity: 0.6; cursor: default; }
  .secondary { background: transparent; color: var(--text); border: 1px solid var(--border2); }
  .secondary:hover { background: var(--surface2); }

  form { display: grid; grid-template-columns: 1fr 1fr; gap: 0.8rem; max-width: 34rem; }
  .wide { grid-column: 1 / -1; }
  form label { display: flex; flex-direction: column; gap: 0.25rem; font-size: 0.8rem; color: var(--text2); }
  form input, form select, .tag-box { background: var(--surface); border: 1px solid var(--border2); border-radius: 6px; color: var(--text); font-size: 0.9rem; min-height: 2.2rem; padding: 0 0.6rem; width: 100%; }
  .field { display: flex; flex-direction: column; gap: 0.25rem; }
  .tag-box { display: flex; flex-wrap: wrap; align-items: center; gap: 0.3rem; padding: 0.25rem 0.4rem; }
  .tag-box:focus-within { outline: 2px solid var(--gold); outline-offset: 2px; }
  .tag-box input { flex: 1; min-width: 10rem; width: auto; min-height: 1.5rem; background: none; border: none; outline: none; padding: 0 0.2rem; }
  .tag { background: var(--surface2); border-radius: 4px; padding: 0.05rem 0.2rem 0.05rem 0.5rem; font-size: 0.82rem; white-space: nowrap; }
  .tag button { background: none; border: none; color: var(--text2); cursor: pointer; padding: 0 0.3rem; font-size: 0.95rem; }
  .tag button:hover { color: var(--text); }
  .error { color: #fca5a5; font-size: 0.84rem; margin: 0; }

  @media (max-width: 800px) { .header { grid-template-columns: 1fr; } h1 { font-size: 1.6rem; } }
</style>
