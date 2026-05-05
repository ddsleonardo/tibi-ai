<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type VideoRecord, type TaskSnapshot } from '../lib/api'
  import StatusBadge from '../lib/StatusBadge.svelte'

  export let name: string
  export let onBack: () => void

  let video: VideoRecord | null = null
  let steps: string[] = []
  let tasks: Record<string, TaskSnapshot> = {}  // step → latest task
  let activeLog: { step: string; task: TaskSnapshot } | null = null
  let error = ''
  let timer: ReturnType<typeof setInterval>

  // Steps that run without prompts in Phase 1
  const RUNNABLE = new Set(['frame_harvest', 'overlap_crops', 'run_ocr', 'damage_summary', 'loot_summary', 'battle_analysis'])

  async function load() {
    try {
      ;[video, steps] = await Promise.all([api.video(name), api.steps()])
    } catch (e: unknown) {
      error = String(e)
    }
  }

  async function refreshTask(step: string) {
    const t = tasks[step]
    if (!t) return
    try {
      tasks[step] = await api.task(t.task_id)
      if (activeLog?.step === step) activeLog = { step, task: tasks[step] }
    } catch {}
  }

  onMount(() => {
    load()
    timer = setInterval(async () => {
      await load()
      for (const step of Object.keys(tasks)) await refreshTask(step)
    }, 2000)
  })
  onDestroy(() => clearInterval(timer))

  async function runStep(step: string) {
    error = ''
    try {
      const { task_id } = await api.runStep(name, step)
      const task = await api.task(task_id)
      tasks[step] = task
      activeLog = { step, task }
    } catch (e: unknown) {
      error = String(e)
    }
  }

  async function cancel(step: string) {
    const t = tasks[step]
    if (!t) return
    try {
      await api.cancelTask(t.task_id)
      tasks[step] = await api.task(t.task_id)
    } catch (e: unknown) {
      error = String(e)
    }
  }

  function stepStatus(step: string): string {
    const t = tasks[step]
    if (t?.status === 'running') return 'running'
    if (t?.status === 'failed') return 'failed'
    return video?.status[step] ?? 'not_started'
  }

  function formatDuration(t: TaskSnapshot): string {
    const end = t.ended_at ?? Date.now() / 1000
    const secs = Math.round(end - t.started_at)
    return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`
  }
</script>

<div class="container">
  <button class="back-btn" on:click={onBack}>← Back</button>
  <h1>{name}</h1>

  {#if error}
    <p class="error">{error}</p>
  {/if}

  {#if video}
    <div class="meta">
      <span><strong>Dungeon:</strong> {video.dungeon || '—'}</span>
      <span><strong>Party:</strong> {video.party || '—'}</span>
      <span><strong>Level:</strong> {video.level ?? '—'}</span>
      <span><strong>Tags:</strong> {video.tags.join(', ') || '—'}</span>
    </div>

    <div class="steps">
      {#each steps as step}
        {@const st = stepStatus(step)}
        {@const task = tasks[step]}
        <div class="step-card" class:active={activeLog?.step === step}>
          <div class="step-header">
            <StatusBadge status={st} {step} />
            <span class="step-name">{step}</span>
            {#if task}
              <span class="step-dur">{formatDuration(task)}</span>
            {/if}
            <div class="step-actions">
              {#if st === 'running'}
                <button class="btn btn-cancel" on:click={() => cancel(step)}>Cancel</button>
              {:else if RUNNABLE.has(step)}
                <button class="btn btn-run" on:click={() => runStep(step)}>Run</button>
              {:else}
                <button class="btn btn-disabled" disabled title="Interactive — Phase 3">Run</button>
              {/if}
              {#if task}
                <button class="btn btn-log" on:click={() => activeLog = activeLog?.step === step ? null : { step, task }}>
                  {activeLog?.step === step ? 'Hide log' : 'Log'}
                </button>
              {/if}
            </div>
          </div>
        </div>
      {/each}
    </div>

    {#if activeLog}
      <div class="log-panel">
        <div class="log-header">
          <strong>{activeLog.step}</strong>
          <span class="log-status">{activeLog.task.status}</span>
          <span class="log-cmd">{activeLog.task.cmd}</span>
        </div>
        <pre class="log-body">{activeLog.task.log.join('\n') || '(no output yet)'}</pre>
      </div>
    {/if}

    {#if video.status['battle_analysis'] === 'done'}
      {@const reportPath = `/output/${name.replace(/\.[^.]+$/, '')}/battle_analysis/summary.html`}
      <div class="report-link">
        <a href={reportPath} target="_blank" rel="noreferrer">Open Battle Analysis Report →</a>
      </div>
    {/if}
  {:else if !error}
    <p>Loading…</p>
  {/if}
</div>

<style>
  .container { padding: 1.5rem; font-family: sans-serif; max-width: 900px; }
  .back-btn { background: none; border: none; cursor: pointer; color: #2563eb; font-size: 0.9rem; margin-bottom: 0.75rem; padding: 0; }
  h1 { margin: 0.25rem 0 1rem; word-break: break-all; }
  .meta { display: flex; flex-wrap: wrap; gap: 1rem; font-size: 0.85rem; margin-bottom: 1.25rem; color: #374151; }
  .steps { display: flex; flex-direction: column; gap: 0.4rem; }
  .step-card { border: 1px solid #e5e7eb; border-radius: 6px; padding: 0.5rem 0.75rem; }
  .step-card.active { border-color: #2563eb; }
  .step-header { display: flex; align-items: center; gap: 0.6rem; }
  .step-name { flex: 1; font-size: 0.9rem; font-weight: 500; }
  .step-dur { font-size: 0.75rem; color: #6b7280; }
  .step-actions { display: flex; gap: 0.4rem; }
  .btn { border: none; border-radius: 4px; padding: 0.2rem 0.6rem; font-size: 0.8rem; cursor: pointer; }
  .btn-run    { background: #2563eb; color: #fff; }
  .btn-cancel { background: #ef4444; color: #fff; }
  .btn-log    { background: #e5e7eb; color: #374151; }
  .btn-disabled { background: #e5e7eb; color: #9ca3af; cursor: default; }
  .log-panel { margin-top: 1rem; border: 1px solid #d1d5db; border-radius: 6px; overflow: hidden; }
  .log-header { display: flex; align-items: center; gap: 0.75rem; background: #f3f4f6; padding: 0.4rem 0.75rem; font-size: 0.8rem; }
  .log-status { font-weight: bold; }
  .log-cmd { color: #6b7280; font-family: monospace; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .log-body { background: #1e1e1e; color: #d4d4d4; padding: 0.75rem; margin: 0; overflow-x: auto; font-size: 0.75rem; line-height: 1.4; max-height: 400px; overflow-y: auto; white-space: pre-wrap; }
  .report-link { margin-top: 1.25rem; }
  .report-link a { color: #2563eb; font-size: 0.9rem; }
  .error { color: #ef4444; }
</style>
