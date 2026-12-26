<script lang="ts">
  import type { SkipFrame, SkipKind, SkipRegion, FrameSkip } from './api'

  export let regions: SkipRegion[]

  const KINDS: { key: SkipKind; label: string; about: string }[] = [
    { key: 'lost',     label: 'Lines may be missing', about: 'The chat turned over completely between two frames, or the tab was switched.' },
    { key: 'repeated', label: 'Lines read twice',     about: 'Most lines were already there, so this was not a real skip. Something covered part of the window.' },
    { key: 'cleared',  label: 'Cleared or covered',   about: 'The window was not full before or after.' },
    { key: 'unknown',  label: 'No image',             about: 'The frame is no longer on disk.' },
  ]
  const NAMES: Record<string, string> = { server_log: 'Server Log', local_chat: 'Local Chat' }
  const EXCERPT = 10   // lines shown on each side of the skip
  const LINE = 13

  let region = regions.find((r) => r.skips.length)?.region ?? regions[0]?.region
  let kind: SkipKind | '' = ''
  let whole = false

  const count = (r: SkipRegion, k: SkipKind) => r.skips.filter((s) => s.kind === k).length

  $: current = regions.find((r) => r.region === region)
  $: if (current && kind && !count(current, kind)) kind = ''
  $: shown = current?.skips.filter((s) => !kind || s.kind === kind) ?? []
  $: about = KINDS.find((k) => k.key === kind)?.about

  /** The rows of the frame to show: its last lines before the skip, its first after. */
  function rows(r: SkipRegion, f: SkipFrame, side: 'before' | 'after', whole: boolean): [number, number] {
    const lines = whole ? f.lines : side === 'before' ? f.lines.slice(-EXCERPT) : f.lines.slice(0, EXCERPT)
    if (!lines.length) return [0, 0]
    return [Math.max(0, r.line_ys[lines[0]] - 1), Math.min(r.height, r.line_ys[lines[lines.length - 1]] + LINE - 1)]
  }

  const sides = (s: FrameSkip) => [
    { side: 'before' as const, frame: s.before, marked: [] as number[] },
    { side: 'after' as const,  frame: s.after,  marked: s.repeated },
  ]
</script>

{#if current}
  <div class="skips">
    <div class="stats">
      {#each regions as r (r.region)}
        <button class:active={r.region === region} aria-pressed={r.region === region} on:click={() => (region = r.region)}>
          <strong>{NAMES[r.region] ?? r.region}</strong>
          {r.skips.length} full skip{r.skips.length === 1 ? '' : 's'} in {r.frames.toLocaleString('en')} frames
        </button>
      {/each}
    </div>

    {#if current.skips.length}
      <div class="kinds" role="group" aria-label="Kind of skip">
        <button class:active={!kind} aria-pressed={!kind} on:click={() => (kind = '')}>All {current.skips.length}</button>
        {#each KINDS.filter((k) => current && count(current, k.key)) as k (k.key)}
          <button class:active={kind === k.key} aria-pressed={kind === k.key} title={k.about} on:click={() => (kind = k.key)}>
            <i class={k.key}></i>{k.label} {count(current, k.key)}
          </button>
        {/each}
        <label><input type="checkbox" bind:checked={whole} /> Whole frames</label>
      </div>
      {#if about}<p class="note">{about}</p>{/if}
    {:else}
      <p class="note">Every frame shares lines with the one before it. Nothing was skipped.</p>
    {/if}

    {#each shown as s (s.after.frame)}
      <section>
        <h4>
          <i class={s.kind}></i>{s.before.timestamp} → {s.after.timestamp}
          <span>
            {s.after.frame - s.before.frame} frames apart ·
            {KINDS.find((k) => k.key === s.kind)?.label}{s.repeated.length ? ` (${s.repeated.length})` : ''}
          </span>
        </h4>
        {#each sides(s) as { side, frame, marked } (side)}
          {@const [top, bottom] = rows(current, frame, side, whole)}
          {#if side === 'after'}<div class="cut {s.kind}"></div>{/if}
          {#if bottom > top}
            <svg viewBox="0 {top} {current.width} {bottom - top}" role="img"
                 aria-label="{side === 'before' ? 'Last lines before' : 'First lines after'} the skip, frame {frame.frame}">
              <image href={frame.image_url} />
              {#each marked as line (line)}
                <rect x="0" y={current.line_ys[line] - 1} width={current.width} height={LINE} />
              {/each}
            </svg>
          {:else}
            <p class="empty">{s.kind === 'unknown' ? 'No image' : 'Empty window'}</p>
          {/if}
        {/each}
      </section>
    {/each}
  </div>
{/if}

<style>
  .skips { display: flex; flex-direction: column; gap: 0.8rem; --lost: #e11d48; --repeated: #d97706; --cleared: #64748b; }
  .stats, .kinds { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
  button { padding: 0.3rem 0.7rem; font-size: 0.82rem; color: var(--text2); background: var(--surface); border: 1px solid var(--border2); border-radius: 6px; cursor: pointer; }
  button:hover  { color: var(--text); }
  button.active { color: var(--text); border-color: var(--gold); }
  .stats strong { margin-right: 0.35rem; color: var(--text); }
  label { display: flex; align-items: center; gap: 0.35rem; margin-left: auto; font-size: 0.82rem; color: var(--text2); }

  i { display: inline-block; width: 0.6rem; height: 0.6rem; margin-right: 0.4rem; border-radius: 50%; background: var(--cleared); }
  i.lost, .cut.lost { background: var(--lost); }
  i.repeated, .cut.repeated { background: var(--repeated); }

  .note { margin: 0; font-size: 0.82rem; color: var(--text2); }
  h4 { margin: 0 0 0.4rem; font-size: 0.85rem; font-variant-numeric: tabular-nums; }
  h4 span { margin-left: 0.4rem; font-weight: 400; color: var(--text2); }
  section { padding-top: 0.7rem; border-top: 1px solid var(--border); }
  svg { display: block; width: 100%; background: #000; }
  rect { fill: var(--repeated); opacity: 0.35; }
  .cut { height: 4px; background: var(--cleared); }
  .empty { margin: 0; padding: 0.5rem; font-size: 0.8rem; color: var(--text3); background: #000; }
</style>
