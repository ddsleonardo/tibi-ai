<script lang="ts">
  import { stepLabel } from './steps'

  export let status: string
  export let step: string

  const NAMES: Record<string, string> = { done: 'Done', running: 'Running', failed: 'Failed' }
</script>

<span class="badge badge-{status}" title="{stepLabel(step)}: {NAMES[status] ?? 'Not started'}">
  {#if status === 'done'}✓{:else if status === 'running'}⟳{:else if status === 'failed'}✗{:else}–{/if}
</span>

<style>
  .badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 1.6rem;
    height: 1.6rem;
    border-radius: 5px;
    font-size: 0.8rem;
    font-weight: 700;
    line-height: 1;
  }
  .badge-done        { background: rgba(34,197,94,0.18); color: #4ade80; border: 1px solid rgba(34,197,94,0.35); }
  .badge-running     { background: rgba(59,130,246,0.2); color: #93c5fd; border: 1px solid rgba(59,130,246,0.4); animation: pulse 1.2s ease-in-out infinite; }
  .badge-failed      { background: rgba(239,68,68,0.18); color: #f87171; border: 1px solid rgba(239,68,68,0.35); }
  .badge-not_started { background: var(--surface2); color: var(--text3); border: 1px solid var(--border); }

  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50%       { opacity: 0.55; }
  }
</style>
