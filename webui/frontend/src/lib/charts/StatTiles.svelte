<script lang="ts">
  export let tiles: { k: string; v: string }[] = []
</script>

<div class="tiles">
  {#each tiles as t}
    <div class="tile">
      <div class="n">{t.v}</div>
      <div class="k">{t.k}</div>
    </div>
  {/each}
</div>

<style>
  .tiles {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 10px;
  }
  .tile {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 10px; padding: 12px 14px;
  }
  .n {
    font-family: var(--mono, ui-monospace, monospace);
    font-size: 1.35rem; font-weight: 600; font-variant-numeric: tabular-nums;
    letter-spacing: -0.01em; line-height: 1.1; color: var(--text);
  }
  .k {
    font-size: 0.66rem; color: var(--text3); text-transform: uppercase;
    letter-spacing: 0.05em; margin-top: 5px;
  }
</style>
