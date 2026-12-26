<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type TaskSnapshot } from './api'
  import { stepLabel } from './steps'
  import { videoTitle } from './videoInfo'

  let tasks: TaskSnapshot[] = []
  let timer: ReturnType<typeof setInterval>

  async function load() {
    try {
      const all = await api.allTasks()
      tasks = all.filter(t => t.status === 'running')
    } catch {}
  }

  async function cancel(task_id: string) {
    try {
      await api.cancelTask(task_id)
      await load()
    } catch {}
  }

  function formatDuration(t: TaskSnapshot): string {
    const secs = Math.round(Date.now() / 1000 - t.started_at)
    return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`
  }

  onMount(() => {
    load()
    timer = setInterval(load, 5000)
  })
  onDestroy(() => clearInterval(timer))
</script>

{#if tasks.length > 0}
  <div class="task-bar">
    <span class="label">Running</span>
    {#each tasks as t}
      <div class="task-chip">
        <span class="task-info">{stepLabel(t.step)} · <a class="video-name" title={t.video}
          href="#/videos/{encodeURIComponent(t.video)}/pipeline">{videoTitle({ name: t.video, dungeon: '' })}</a></span>
        <span class="task-dur">{formatDuration(t)}</span>
        <button class="kill-btn" title="Cancel task" on:click={() => cancel(t.task_id)}>✕</button>
      </div>
    {/each}
  </div>
{/if}

<style>
  .task-bar {
    position: fixed;
    bottom: 0; left: 0; right: 0;
    background: var(--surface);
    border-top: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.45rem 1.25rem;
    font-size: 0.78rem;
    z-index: 100;
    flex-wrap: wrap;
  }
  .label { color: var(--text3); font-weight: 600; font-size: 0.78rem; flex-shrink: 0; }
  .task-chip {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 0.2rem 0.5rem;
  }
  .task-info { color: var(--text2); }
  .video-name { color: var(--text); max-width: 14rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: bottom; }
  .task-dur { color: var(--text3); font-variant-numeric: tabular-nums; }
  .kill-btn {
    background: none;
    border: none;
    color: var(--red);
    cursor: pointer;
    font-size: 0.72rem;
    padding: 0 0.1rem;
    line-height: 1;
    opacity: 0.7;
    transition: opacity 0.1s;
  }
  .kill-btn:hover { opacity: 1; }
</style>
