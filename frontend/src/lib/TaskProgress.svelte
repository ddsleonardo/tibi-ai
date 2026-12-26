<script lang="ts">
  import type { TaskSnapshot } from './api'
  import { clock } from './videoInfo'

  export let task: TaskSnapshot
</script>

{#if task.progress}
  <span class="wrap">
    <progress max="100" value={task.progress.percent}></progress>
    {task.progress.percent}% · {clock(task.progress.eta_s)} left
  </span>
{/if}

<style>
  .wrap { display: inline-flex; align-items: center; gap: 0.45rem; color: var(--text2); font-size: 0.78rem; font-variant-numeric: tabular-nums; white-space: nowrap; }
  progress { appearance: none; width: 7rem; height: 5px; border: none; border-radius: 3px; overflow: hidden; background: var(--border); }
  progress::-webkit-progress-bar   { background: var(--border); }
  progress::-webkit-progress-value { background: var(--blue); }
  progress::-moz-progress-bar      { background: var(--blue); }
</style>
