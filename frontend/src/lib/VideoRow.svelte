<script lang="ts">
  import { api, type HuntSummary, type TaskSnapshot, type VideoRecord } from './api'
  import CreatureSprite from './CreatureSprite.svelte'
  import StepProgress from './StepProgress.svelte'
  import { isAnalysed, runningLabel } from './steps'
  import { clock, compact, dateLabel, videoTitle } from './videoInfo'

  export let video: VideoRecord
  export let steps: string[]
  export let summary: HuntSummary | undefined
  /** Task currently running on this video, if any. */
  export let running: TaskSnapshot | undefined

  let noImage = false

  $: title = videoTitle(video)
  $: date  = dateLabel(video.name)
  $: chips = [video.party, video.level != null ? `Level ${video.level}` : '', ...video.tags].filter(Boolean)
</script>

<a class="row" href="#/videos/{encodeURIComponent(video.name)}" title={video.name}>
  <span class="shot">
    {#if !noImage}
      <img src={api.thumbnailUrl(video.name, 'game')} alt="" loading="lazy" on:error={() => (noImage = true)} />
    {/if}
  </span>
  <span class="name">
    <strong>{title}</strong>
    {#if date && date !== title}<span class="date">{date}</span>{/if}
  </span>
  <span class="chips">
    {#if running}<span class="running">{runningLabel(running)}</span>{/if}
    {#each chips as c}<span>{c}</span>{/each}
  </span>
  <span class="num length">{video.media.duration_s != null ? clock(video.media.duration_s) : ''}</span>
  {#if isAnalysed(video.status) && summary}
    <span class="num">{compact(summary.damage)}<small>damage</small></span>
    <span class="num">{summary.duration_s ? compact(summary.damage / summary.duration_s) : '–'}<small>per second</small></span>
    <span class="num">{summary.kills.toLocaleString('en')}<small>kills</small></span>
    <span class="sprites">
      {#each summary.creatures.slice(0, 3) as c (c.name)}<CreatureSprite name={c.name} size={28} />{/each}
    </span>
  {:else}
    <span class="pending"><StepProgress {steps} status={video.status} running={running?.step} /></span>
  {/if}
</a>

<style>
  .row {
    display: grid; align-items: center; gap: 0 1.1rem; padding: 0.45rem 0.9rem 0.45rem 0.45rem;
    grid-template-columns: 5rem minmax(11rem, 1.2fr) minmax(0, 1fr) 4rem 4.5rem 5rem 4rem 5.5rem;
    color: inherit; text-decoration: none; font-size: 0.9rem;
  }
  .row:hover { background: var(--surface2); }
  .row:focus-visible { outline-offset: -2px; }

  .shot { aspect-ratio: 16 / 10; border-radius: 5px; overflow: hidden; background: var(--surface2); }
  .shot img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .name { min-width: 0; line-height: 1.35; }
  .name strong { display: block; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .date { font-size: 0.78rem; color: var(--text2); }
  .chips { display: flex; flex-wrap: wrap; gap: 0.3rem; }
  .chips span { background: var(--surface2); color: var(--text2); border-radius: 4px; padding: 0.05rem 0.45rem; font-size: 0.74rem; white-space: nowrap; }
  .row:hover .chips span { background: var(--border); }
  .chips .running, .row:hover .chips .running { background: var(--blue-d); color: #fff; font-weight: 600; }

  .num { text-align: right; font-weight: 600; line-height: 1.25; font-variant-numeric: tabular-nums; }
  .length { font-weight: 400; color: var(--text2); }
  small { display: block; font-size: 0.7rem; font-weight: 400; color: var(--text3); white-space: nowrap; }
  .sprites { display: flex; justify-content: flex-end; }
  .pending { grid-column: 5 / -1; display: flex; }

  @media (max-width: 1000px) {
    .row { grid-template-columns: 5rem minmax(0, 1fr) auto auto; column-gap: 0.7rem; }
    .name strong { white-space: normal; }
    .chips, .sprites, .num:nth-of-type(6), .num:nth-of-type(7) { display: none; }
    .pending { grid-column: 2 / -1; padding-top: 0.4rem; }
  }
</style>
