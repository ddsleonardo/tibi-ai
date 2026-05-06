<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type TaskSnapshot } from './api'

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
    <span class="label">Running:</span>
    {#each tasks as t}
      <div class="task-chip">
        <span class="task-info">{t.step} · <span class="video-name">{t.video}</span></span>
        <span class="task-dur">{formatDuration(t)}</span>
        <button class="kill-btn" title="Cancel task" on:click={() => cancel(t.task_id)}>✕</button>
      </div>
    {/each}
  </div>
{/if}

<style>
  .task-bar {
    position: fixed;
    bottom: 0;
    left: 0;
    right: 0;
    background: #1e293b;
    color: #e2e8f0;
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.4rem 1rem;
    font-size: 0.78rem;
    z-index: 100;
    flex-wrap: wrap;
  }
  .label { color: #94a3b8; font-weight: 600; flex-shrink: 0; }
  .task-chip {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    background: #334155;
    border-radius: 4px;
    padding: 0.15rem 0.4rem;
  }
  .task-info { color: #e2e8f0; }
  .video-name { color: #93c5fd; max-width: 14rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: bottom; }
  .task-dur { color: #94a3b8; }
  .kill-btn {
    background: none;
    border: none;
    color: #f87171;
    cursor: pointer;
    font-size: 0.7rem;
    padding: 0 0.1rem;
    line-height: 1;
  }
  .kill-btn:hover { color: #ef4444; }
</style>
