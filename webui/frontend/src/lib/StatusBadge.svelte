<script lang="ts">
  export let status: string
  export let step: string
</script>

<span class="badge badge-{status}" title={step}>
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
  .badge-running     { background: rgba(245,158,11,0.18); color: #fbbf24; border: 1px solid rgba(245,158,11,0.35); animation: pulse 1.2s ease-in-out infinite; }
  .badge-failed      { background: rgba(239,68,68,0.18); color: #f87171; border: 1px solid rgba(239,68,68,0.35); }
  .badge-not_started { background: rgba(100,116,139,0.15); color: var(--text3); border: 1px solid var(--border); }

  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50%       { opacity: 0.55; }
  }
</style>
