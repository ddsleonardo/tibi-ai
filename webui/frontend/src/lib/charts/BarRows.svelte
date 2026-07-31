<script lang="ts">
  // Horizontal CSS bars for attribution / crit-rate / charm-proc widgets.
  // Each row: label · track (fill scaled to `frac` of the widest) · value.
  import { TYPE_COLORS, type BarRow } from './theme'

  export let rows: BarRow[] = []

  let tipEl: HTMLDivElement
  let tipHtml = ''
  let tipShown = false

  function move(e: MouseEvent, html?: string) {
    if (!html) return
    tipHtml = html
    tipShown = true
    const w = tipEl?.offsetWidth || 240
    const h = tipEl?.offsetHeight || 60
    tipEl.style.left = Math.min(e.clientX + 14, window.innerWidth - w - 12) + 'px'
    tipEl.style.top = Math.min(e.clientY + 16, window.innerHeight - h - 8) + 'px'
  }
  function hide() { tipShown = false }
</script>

<div class="chart">
  {#each rows as r}
    <div
      class="row"
      role="presentation"
      on:mousemove={(e) => move(e, r.tip)}
      on:mouseleave={hide}
    >
      <div class="row-label" title={r.label}>{r.label}</div>
      <div class="track">
        <div class="fill" style="width:{Math.max(r.frac * 100, 2)}%;background:{r.color ?? TYPE_COLORS[r.type] ?? TYPE_COLORS.unknown}"></div>
      </div>
      <div class="row-val">{r.valMain}{#if r.valSub}<span class="sub">{r.valSub}</span>{/if}</div>
    </div>
  {/each}
</div>

<div class="tt" class:show={tipShown} bind:this={tipEl}>{@html tipHtml}</div>

<style>
  .chart {
    display: grid;
    grid-template-columns: max-content 1fr max-content;
    gap: 6px 10px;
    align-items: center;
  }
  .row { display: contents; }
  .row-label {
    font-family: var(--mono, ui-monospace, monospace);
    font-size: 0.72rem; text-align: right; color: var(--text);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 150px;
  }
  .track { position: relative; height: 17px; background: var(--surface2); border-radius: 5px; }
  .fill {
    position: absolute; left: 0; top: 0; bottom: 0; border-radius: 5px; min-width: 3px;
    transition: filter 0.12s ease;
  }
  .row:hover .fill { filter: brightness(1.12) saturate(1.05); }
  .row-val {
    font-family: var(--mono, ui-monospace, monospace);
    font-size: 0.72rem; font-variant-numeric: tabular-nums; color: var(--text2);
    text-align: right; white-space: nowrap;
  }
  .row-val .sub { color: var(--text3); font-size: 0.62rem; margin-left: 5px; }

  .tt {
    position: fixed; z-index: 4000; pointer-events: none; opacity: 0;
    background: #0b1220; color: #e2e8f0; border: 1px solid var(--border);
    font-family: var(--mono, ui-monospace, monospace); font-size: 0.72rem;
    padding: 7px 9px; border-radius: 7px; max-width: 260px; line-height: 1.5;
    box-shadow: 0 6px 22px rgba(0,0,0,0.4); transition: opacity 0.1s ease;
  }
  .tt.show { opacity: 1; }
  .tt :global(.muted) { opacity: 0.7; }
</style>
