<script lang="ts">
  import { api, type HuntSummary, type VideoRecord } from './api'
  import CreatureSprite from './CreatureSprite.svelte'
  import { isAnalysed, requiredSteps, stepLabel } from './steps'
  import { clock, compact, dateLabel, videoTitle } from './videoInfo'

  export let video: VideoRecord
  export let steps: string[]
  export let summary: HuntSummary | undefined
  /** Step currently running on this video, if any. */
  export let running: string | undefined

  let noImage = false

  $: title  = videoTitle(video)
  $: date   = dateLabel(video.name)
  $: needed = requiredSteps(steps)
  $: done   = needed.filter((s) => video.status[s] === 'done')
  $: next   = needed.find((s) => video.status[s] !== 'done')
  $: chips  = [video.party, video.level != null ? `Level ${video.level}` : '', ...video.tags].filter(Boolean)
</script>

<a class="card" href="#/videos/{encodeURIComponent(video.name)}" title={video.name}>
  <div class="shot">
    {#if noImage}
      <span class="no-image">No preview</span>
    {:else}
      <img src={api.thumbnailUrl(video.name, 'game')} alt="" loading="lazy" on:error={() => (noImage = true)} />
    {/if}
    {#if running}<span class="running">{stepLabel(running)}…</span>{/if}
    {#if video.media.duration_s != null}<span class="length">{clock(video.media.duration_s)}</span>{/if}
  </div>

  <div class="body">
    <h3>{title}</h3>
    {#if date && date !== title}<p class="date">{date}</p>{/if}
    {#if chips.length}
      <div class="chips">{#each chips as c}<span>{c}</span>{/each}</div>
    {/if}

    <div class="foot">
      {#if isAnalysed(video.status) && summary}
        <dl>
          <div><dt>Damage</dt><dd>{compact(summary.damage)}</dd></div>
          {#if summary.duration_s}
            <div><dt>Per second</dt><dd>{compact(summary.damage / summary.duration_s)}</dd></div>
          {/if}
          <div><dt>Kills</dt><dd>{summary.kills.toLocaleString('en')}</dd></div>
        </dl>
        <div class="sprites">
          {#each summary.creatures.slice(0, 3) as c (c.name)}<CreatureSprite name={c.name} size={30} />{/each}
        </div>
      {:else}
        <div class="progress">
          <div class="segments" aria-hidden="true">
            {#each needed as s (s)}
              <i class:done={video.status[s] === 'done'} class:active={running === s}></i>
            {/each}
          </div>
          <p>{done.length} of {needed.length} steps{next ? ` · next: ${stepLabel(next)}` : ''}</p>
        </div>
      {/if}
    </div>
  </div>
</a>

<style>
  .card {
    display: flex; flex-direction: column; overflow: hidden;
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    color: inherit; text-decoration: none; transition: border-color 0.15s;
  }
  .card:hover { border-color: var(--gold); }

  .shot { position: relative; aspect-ratio: 16 / 10; background: var(--surface2); overflow: hidden; }
  .shot img { width: 100%; height: 100%; object-fit: cover; display: block; transition: transform 0.3s; }
  .card:hover .shot img { transform: scale(1.03); }
  .no-image { position: absolute; inset: 0; display: grid; place-items: center; color: var(--text3); font-size: 0.8rem; }
  .length, .running {
    position: absolute; bottom: 0.5rem; border-radius: 4px; padding: 0.05rem 0.4rem;
    font-size: 0.75rem; font-weight: 600; font-variant-numeric: tabular-nums;
  }
  .length  { right: 0.5rem; background: rgba(0, 0, 0, 0.78); color: #fff; }
  .running { left: 0.5rem; background: var(--blue-d); color: #fff; }

  .body { display: flex; flex-direction: column; flex: 1; padding: 0.8rem 0.9rem 0.9rem; }
  h3 { margin: 0; font-size: 1rem; font-weight: 650; line-height: 1.3; }
  .date { margin: 0.1rem 0 0; font-size: 0.8rem; color: var(--text2); }
  .chips { display: flex; flex-wrap: wrap; gap: 0.3rem; margin-top: 0.55rem; }
  .chips span { background: var(--surface2); color: var(--text2); border-radius: 4px; padding: 0.05rem 0.45rem; font-size: 0.74rem; }

  .foot { margin-top: auto; padding-top: 0.8rem; display: flex; align-items: flex-end; justify-content: space-between; gap: 0.5rem; }
  dl { display: flex; gap: 1rem; margin: 0; }
  dt { font-size: 0.7rem; color: var(--text3); white-space: nowrap; }
  dd { margin: 0; font-size: 0.98rem; font-weight: 650; line-height: 1.3; }
  .sprites { display: flex; }

  .progress { flex: 1; }
  .progress p { margin: 0.35rem 0 0; font-size: 0.76rem; color: var(--text3); }
  .segments { display: flex; gap: 3px; }
  .segments i { flex: 1; height: 4px; border-radius: 2px; background: var(--border); }
  .segments i.done   { background: var(--green-d); }
  .segments i.active { background: var(--blue); }
</style>
