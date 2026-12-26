<script lang="ts">
  import FrameLightbox from './FrameLightbox.svelte'
  import type { SkipFrame, SkipKind, SkipRegion, FrameSkip } from './api'

  export let name: string
  export let regions: SkipRegion[]

  const KINDS: { key: SkipKind; label: string; about: string }[] = [
    { key: 'lost',     label: 'Lines may be missing', about: 'The chat turned over completely between two frames, or the tab was switched.' },
    { key: 'repeated', label: 'Lines read twice',     about: 'Not a real skip: a game window opened or closed over part of the chat, and every line was kept again. Re-run “Crop new lines” to fix it.' },
    { key: 'covered',  label: 'Partly covered',       about: 'Not a skip: a game window opened or closed over part of the chat. Only the new lines were kept.' },
    { key: 'cleared',  label: 'Cleared',   about: 'The window was not full before or after.' },
    { key: 'unknown',  label: 'No image',             about: 'The frame is no longer on disk.' },
  ]
  const NAMES: Record<string, string> = { server_log: 'Server Log', local_chat: 'Local Chat' }
  const EXCERPT = 10   // lines shown on each side of the skip
  const LINE = 13

  let region = regions.find((r) => r.skips.length)?.region ?? regions[0]?.region
  let kind: SkipKind | '' = ''
  let whole = false

  const count = (r: SkipRegion, k: SkipKind) => r.skips.filter((s) => s.kind === k).length
  const isSkip = (s: FrameSkip) => s.kind !== 'covered' && s.kind !== 'repeated'
  const skips = (r: SkipRegion) => r.skips.filter(isSkip).length

  $: current = regions.find((r) => r.region === region)
  $: if (current && kind && !count(current, kind)) kind = ''
  $: shown = current?.skips.filter((s) => !kind || s.kind === kind) ?? []
  $: about = KINDS.find((k) => k.key === kind)?.about

  /** The rows of the frame to show. A real skip reads on across the cut: last lines
   *  before, first after. Otherwise both ends are shown, where the match is. */
  function rows(r: SkipRegion, f: SkipFrame, fromEnd: boolean, whole: boolean): [number, number] {
    const lines = whole ? f.lines : fromEnd ? f.lines.slice(-EXCERPT) : f.lines.slice(0, EXCERPT)
    if (!lines.length) return [0, 0]
    return [Math.max(0, r.line_ys[lines[0]] - 1), Math.min(r.height, r.line_ys[lines[lines.length - 1]] + LINE - 1)]
  }

  // ── The video itself ──────────────────────────────────────────────────
  let watching: FrameSkip | null = null
  let frame = 0

  function watch(s: FrameSkip, at = s.before.frame) {
    watching = s
    frame = at
  }

  function stepSkip(dir: 1 | -1) {
    const next = watching && shown[shown.indexOf(watching) + dir]
    if (next) watch(next)
  }

  function position(s: FrameSkip, frame: number): string {
    const from = s.before.frame, to = s.after.frame
    if (frame === from) return 'last frame before the skip'
    if (frame === to) return 'first frame after the skip'
    if (frame < from) return `${from - frame} frames before the skip`
    if (frame > to) return `${frame - to} frames past the skip`
    return `${frame - from} of ${to - from} into the gap`
  }

  const sides = (s: FrameSkip) => [
    { side: 'before' as const, frame: s.before, marked: [] as number[] },
    { side: 'after' as const,  frame: s.after,  marked: s.repeated },
  ]
</script>

{#if watching}
  <FrameLightbox {name} bind:frame item="skip" onItem={stepSkip} onClose={() => (watching = null)}>
    · {position(watching, frame)} · skip {shown.indexOf(watching) + 1} of {shown.length}
    <svelte:fragment slot="actions">
      <button on:click={() => watching && (frame = watching.before.frame)}>Before</button>
      <button on:click={() => watching && (frame = watching.after.frame)}>After</button>
    </svelte:fragment>
  </FrameLightbox>
{/if}

{#if current}
  <div class="skips">
    <div class="stats">
      {#each regions as r (r.region)}
        <button class:active={r.region === region} aria-pressed={r.region === region} on:click={() => (region = r.region)}>
          <strong>{NAMES[r.region] ?? r.region}</strong>
          {skips(r)} full skip{skips(r) === 1 ? '' : 's'} in {r.frames.toLocaleString('en')} frames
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
            {KINDS.find((k) => k.key === s.kind)?.label}{s.new === null ? '' : `: ${s.repeated.length} lines already seen, ${s.new} new`}
          </span>
          <button on:click={() => watch(s)}>Browse video</button>
        </h4>
        {#each sides(s) as { side, frame, marked } (side)}
          {@const [top, bottom] = rows(current, frame, side === 'before' || !isSkip(s), whole)}
          {#if side === 'after'}<div class="cut {s.kind}"></div>{/if}
          {#if bottom > top}
            <button class="excerpt" title="Show this frame of the video" on:click={() => watch(s, frame.frame)}>
            <svg viewBox="0 {top} {current.width} {bottom - top}" role="img"
                 aria-label="The chat {side}, frame {frame.frame}">
              <image href={frame.image_url} />
              {#each marked as line (line)}
                <rect class={s.kind} x="0" y={current.line_ys[line] - 1} width={current.width} height={LINE} />
              {/each}
            </svg>
            </button>
          {:else}
            <p class="empty">{s.kind === 'unknown' ? 'No image' : 'Empty window'}</p>
          {/if}
        {/each}
      </section>
    {/each}
  </div>
{/if}

<style>
  .skips { display: flex; flex-direction: column; gap: 0.8rem; --lost: #e11d48; --repeated: #d97706; --covered: #2563eb; --cleared: #64748b; }
  .stats, .kinds { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
  button { padding: 0.3rem 0.7rem; font-size: 0.82rem; color: var(--text2); background: var(--surface); border: 1px solid var(--border2); border-radius: 6px; cursor: pointer; }
  button:hover  { color: var(--text); }
  button.active { color: var(--text); border-color: var(--gold); }
  .stats strong { margin-right: 0.35rem; color: var(--text); }
  label { display: flex; align-items: center; gap: 0.35rem; margin-left: auto; font-size: 0.82rem; color: var(--text2); }

  i { display: inline-block; width: 0.6rem; height: 0.6rem; margin-right: 0.4rem; border-radius: 50%; background: var(--cleared); }
  i.lost, .cut.lost { background: var(--lost); }
  i.repeated, .cut.repeated { background: var(--repeated); }
  i.covered, .cut.covered { background: var(--covered); }

  .note { margin: 0; font-size: 0.82rem; color: var(--text2); }
  h4 { display: flex; flex-wrap: wrap; align-items: center; margin: 0 0 0.4rem; font-size: 0.85rem; font-variant-numeric: tabular-nums; }
  h4 button { margin-left: auto; }
  button.excerpt { display: block; width: 100%; padding: 0; border: none; border-radius: 0; cursor: zoom-in; }
  h4 span { margin-left: 0.4rem; font-weight: 400; color: var(--text2); }
  section { padding-top: 0.7rem; border-top: 1px solid var(--border); }
  svg { display: block; width: 100%; background: #000; }
  rect { fill: var(--repeated); opacity: 0.35; }
  rect.covered { fill: var(--covered); opacity: 0.45; }
  .cut { height: 4px; background: var(--cleared); }
  .empty { margin: 0; padding: 0.5rem; font-size: 0.8rem; color: var(--text3); background: #000; }
</style>
