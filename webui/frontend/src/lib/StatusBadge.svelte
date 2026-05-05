<script lang="ts">
  export let status: string
  export let step: string
</script>

<span class="badge badge-{status}" title={step}>
  {#if status === 'done'}✓{:else if status === 'running'}⟳{:else if status === 'failed'}✗{:else}–{/if}
</span>

<style>
  .badge {
    display: inline-block;
    width: 1.5rem;
    height: 1.5rem;
    line-height: 1.5rem;
    text-align: center;
    border-radius: 4px;
    font-size: 0.8rem;
    font-weight: bold;
  }
  .badge-done      { background: #22c55e; color: #fff; }
  .badge-running   { background: #f59e0b; color: #fff; animation: spin 1s linear infinite; }
  .badge-failed    { background: #ef4444; color: #fff; }
  .badge-not_started { background: #d1d5db; color: #6b7280; }

  @keyframes spin {
    from { transform: rotate(0deg); }
    to   { transform: rotate(360deg); }
  }
</style>
