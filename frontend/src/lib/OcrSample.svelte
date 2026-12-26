<script lang="ts">
  import { tick } from 'svelte'
  import { api, type OcrSampleFrame, type OcrSampleLine, type OcrSegment } from './api'

  export let name: string
  export let frames: OcrSampleFrame[]
  /** Word glyphs switched off for this video. */
  export let disabled: string[]
  export let onChanged: (frames: OcrSampleFrame[]) => Promise<void>

  const LINE = 13   // the game's line height, in pixels of the frame image

  const suspicious = (l: OcrSampleLine) => !l.has_timestamp && !l.is_continuation
  // Every line of a frame shares one scale, set by its longest line.
  const width = (f: OcrSampleFrame) =>
    Math.max(600, ...f.lines.map((l) => (l.segments?.at(-1)?.x_end ?? 0) + 6))

  // ── Selecting part of a line ──────────────────────────────────────────
  const SPACE = 4   // MIN_SPACE_GAP in core/ocr.py

  /** The smallest things that can be selected: one matched glyph each. */
  type Unit = { x0: number; x1: number; text: string; segment: OcrSegment }
  const unitsOf = (l: OcrSampleLine): Unit[] => (l.segments ?? []).flatMap((segment) =>
    (segment.chars ?? [[segment.x_start, segment.x_end, segment.text] as const])
      .map(([x0, x1, text]) => ({ x0, x1, text, segment })))

  let sel: { frame: number; y: number; units: Unit[]; from: number; to: number; span?: [number, number] } | null = null
  let dragging = false
  let moved = false
  let phrase = ''
  let busy = false
  let error = ''

  // ── Word glyphs that disagree with the letters ────────────────────────
  type Hit = { frame: number; line: OcrSampleLine; segment: OcrSegment }
  let onlyDiffering = false

  const differs = (l: OcrSampleLine) => !!l.segments?.some((s) => s.letters !== undefined)

  $: differences = (() => {
    const out: Record<string, { word: string; letters: string; hits: Hit[] }> = {}
    for (const f of frames) for (const line of f.lines) for (const segment of line.segments ?? []) {
      if (segment.letters === undefined) continue
      const key = `${segment.text}\n${segment.letters}`
      out[key] ??= { word: segment.text, letters: segment.letters, hits: [] }
      out[key].hits.push({ frame: f.frame_no, line, segment })
    }
    return Object.values(out).sort((a, b) => b.hits.length - a.hits.length)
  })()
  $: if (!differences.length) onlyDiffering = false

  /** Select the whole word around a disagreement, with the letters' reading filled in. */
  function selectDifference({ frame, line, segment }: Hit) {
    const units = unitsOf(line)
    const [x0, x1, text] = segment.whole_word ?? [segment.x_start, segment.x_end, segment.text]
    const touched = units.flatMap((u, i) => (u.x0 < x1 && u.x1 > x0 ? [i] : []))
    sel = { frame, y: line.y ?? 0, units, from: touched[0], to: touched[touched.length - 1], span: [x0, x1] }
    phrase = text
    error = ''
  }

  async function goTo(hit: Hit) {
    selectDifference(hit)
    await tick()
    document.getElementById(`sample-${hit.frame}-${hit.line.y}`)?.scrollIntoView({ block: 'center' })
  }

  $: chosen = sel ? sel.units.slice(Math.min(sel.from, sel.to), Math.max(sel.from, sel.to) + 1) : []
  // Pixels to cut: what is selected, unless the letters say where the word is.
  $: span = sel?.span ?? (chosen.length ? [chosen[0].x0, chosen[chosen.length - 1].x1] : [0, 0])
  $: words = [...new Set(chosen.filter((u) => u.segment.glyph === 'word').map((u) => u.text))]

  /** The glyph under the pointer, or the nearest one. */
  function unitAt(e: PointerEvent, units: Unit[], w: number): number {
    const box = (e.currentTarget as Element).getBoundingClientRect()
    const x = ((e.clientX - box.left) / box.width) * w
    const away = units.map((u) => Math.max(u.x0 - x, x - u.x1, 0))
    return away.indexOf(Math.min(...away))
  }

  function down(e: PointerEvent, frame: number, line: OcrSampleLine, w: number) {
    if (busy || e.button !== 0) return
    const units = unitsOf(line)
    const at = unitAt(e, units, w)
    ;(e.currentTarget as Element).setPointerCapture(e.pointerId)
    sel = { frame, y: line.y ?? 0, units, from: at, to: at }
    dragging = true
    moved = false
    error = ''
  }

  function move(e: PointerEvent, w: number) {
    if (!dragging || !sel) return
    const to = unitAt(e, sel.units, w)
    if (to !== sel.from) moved = true
    sel = { ...sel, to }
  }

  function up(line: OcrSampleLine) {
    if (!dragging || !sel) return
    dragging = false
    const hit = sel.units[sel.from].segment
    if (!moved && hit.letters !== undefined) return selectDifference({ frame: sel.frame, line, segment: hit })
    if (!moved) {   // a plain click takes the whole coloured piece
      const { units, from } = sel
      const segment = units[from].segment
      sel = { ...sel, from: units.findIndex((u) => u.segment === segment),
              to: units.findLastIndex((u) => u.segment === segment) }
    }
    const picked = sel.units.slice(Math.min(sel.from, sel.to), Math.max(sel.from, sel.to) + 1)
    phrase = picked.map((u, i) => (i && u.x0 - picked[i - 1].x1 >= SPACE ? ' ' : '') + u.text).join('')
  }

  /** Change the word glyphs, then show how the same frames read now. */
  async function apply(change: () => Promise<unknown>) {
    busy = true
    error = ''
    try {
      await change()
      await onChanged(await api.rereadOcrSample(name))
      sel = null
    } catch (e: unknown) {
      const message = e instanceof Error ? e.message : String(e)
      error = message.match(/"detail":"([^"]+)"/)?.[1] ?? message
    } finally {
      busy = false
    }
  }

  const create = () => apply(() => api.createWordGlyph(name, {
    phrase, frame_no: sel!.frame, y: sel!.y, x_start: span[0], x_end: span[1],
  }))
  const disable = (word: string) => apply(() => api.putGlyphBlacklist(name, [...disabled, word]))
  const enable  = (word: string) => apply(() => api.putGlyphBlacklist(name, disabled.filter((d) => d !== word)))
</script>

<svelte:window on:keydown={(e) => { if (e.key === 'Escape' && !busy) sel = null }} />

<div class="samples">
  <div class="legend">
    <strong>{frames.length} frames</strong>
    <span><i class="word"></i> word glyph</span>
    <span><i class="char"></i> character glyphs</span>
    <span><i class="differs"></i> the letters read differently</span>
    <span>⚠ no game timestamp</span>
  </div>
  {#if differences.length}
    <div class="differences">
      <strong>Check these word glyphs</strong>
      {#each differences as d}
        <button disabled={busy} title="Go to the first one" on:click={() => goTo(d.hits[0])}>
          “{d.word}”, but the letters read “{d.letters}” <span>{d.hits.length}×</span>
        </button>
      {/each}
      <label><input type="checkbox" bind:checked={onlyDiffering} /> Show only these lines</label>
    </div>
  {/if}
  <p class="note">
    Click a word, or drag across part of a line, to disable its word glyph or make a new one.
    “Read text” uses the changes the next time it runs.
  </p>
  {#if disabled.length}
    <p class="disabled">
      Disabled in this video:
      {#each disabled as d (d)}
        <button disabled={busy} title="Use this word glyph again" on:click={() => enable(d)}>{d} ✕</button>
      {/each}
    </p>
  {/if}
  {#if error && !sel}<p class="error" role="alert">{error}</p>{/if}

  {#each onlyDiffering ? frames.filter((f) => f.lines.some(differs)) : frames as frame (frame.frame_no)}
    <section>
      <h4>{frame.video_timestamp} <span>frame {frame.frame_no}</span></h4>
      {#if !frame.lines.length}
        <img src={frame.frame_image_url} alt="The chat in frame {frame.frame_no}" />
        <p class="note">No text recognised.</p>
      {:else if !frame.lines[0].segments}
        <img src={frame.frame_image_url} alt="The chat in frame {frame.frame_no}" />
        {#each frame.lines as line}
          <p class="plain">{suspicious(line) ? '⚠ ' : ''}{line.text}</p>
        {/each}
        <p class="note">This is an older sample. Re-run the step to see it line by line.</p>
      {:else}
        {@const w = width(frame)}
        {#each onlyDiffering ? frame.lines.filter(differs) : frame.lines as line (line.y)}
          {@const height = LINE * (differs(line) ? 3 : 2)}
          <div class="line" id="sample-{frame.frame_no}-{line.y}">
            <span class="warn" title="No game timestamp">{suspicious(line) ? '⚠' : ''}</span>
            <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
            <svg viewBox="0 0 {w} {height}" role="img" aria-label={line.text}
                 on:pointerdown={(e) => down(e, frame.frame_no, line, w)} on:pointermove={(e) => move(e, w)}
                 on:pointerup={() => up(line)} on:pointercancel={() => { dragging = false; sel = null }}>
              <svg width={w} height={LINE} viewBox="0 {(line.y ?? 0) - 1} {w} {LINE}">
                <image href={frame.frame_image_url} />
              </svg>
              {#each line.segments ?? [] as s (s.x_start)}
                <rect class={s.letters === undefined ? s.glyph : 'differs'} x={s.x_start - 1} y={LINE} width={s.x_end - s.x_start + 2} height={LINE - 1} rx="1.5" />
                <text x={s.x_start} y={LINE * 2 - 3.5} textLength={s.x_end - s.x_start} lengthAdjust="spacingAndGlyphs">{s.text}</text>
                {#if s.letters !== undefined}
                  <text class="letters" x={s.x_start} y={LINE * 3 - 3.5}>{s.letters || '(nothing)'}</text>
                {/if}
              {/each}
              {#if sel?.frame === frame.frame_no && sel.y === line.y && chosen.length}
                <rect class="selected" x={span[0] - 1.5} y="0.5" rx="1.5"
                      width={span[1] - span[0] + 3} height={height - 1} />
              {/if}
            </svg>
          </div>
          {#if sel?.frame === frame.frame_no && sel.y === line.y && !dragging}
            <form class="actions" on:submit|preventDefault={create}>
              <label>Text in the image <input bind:value={phrase} disabled={busy} spellcheck="false" /></label>
              <button type="submit" class="primary" disabled={busy || !phrase.trim()} title="Used for every video">Create word glyph</button>
              {#each words as word (word)}
                <button type="button" disabled={busy} on:click={() => disable(word)}>Disable “{word}” in this video</button>
              {/each}
              <button type="button" disabled={busy} on:click={() => (sel = null)}>Cancel</button>
              {#if busy}<span class="note">Reading the frames again…</span>{/if}
              {#if error}<span class="error" role="alert">{error}</span>{/if}
            </form>
          {/if}
        {/each}
      {/if}
    </section>
  {/each}
</div>

<style>
  .samples { display: flex; flex-direction: column; gap: 1.25rem; --word: #2563eb; --char: #c2410c; --differs: #be123c; }
  .legend  { display: flex; flex-wrap: wrap; gap: 0.4rem 1.1rem; font-size: 0.8rem; color: var(--text2); }
  .legend i { display: inline-block; width: 0.8rem; height: 0.8rem; border-radius: 3px; vertical-align: -0.1rem; }
  i.word { background: var(--word); }
  i.char { background: var(--char); }
  i.differs { background: var(--differs); outline: 1.5px solid #fff; outline-offset: -1.5px; }

  h4 { margin: 0 0 0.4rem; font-size: 0.85rem; font-variant-numeric: tabular-nums; }
  h4 span { margin-left: 0.4rem; font-weight: 400; color: var(--text3); }
  .line { display: flex; align-items: center; gap: 0.3rem; padding: 0.2rem 0; border-top: 1px solid var(--border); }
  .warn { flex: 0 0 1rem; font-size: 0.8rem; color: var(--amber); }
  .line > svg { flex: 1; min-width: 0; display: block; cursor: pointer; user-select: none; touch-action: pan-y; }
  rect.selected { fill: none; stroke: var(--gold); stroke-width: 1.5; }

  text.letters { fill: var(--amber); }

  .actions, .disabled, .differences { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; font-size: 0.82rem; }
  .actions  { padding: 0.5rem 0.6rem; margin: 0.1rem 0 0.4rem 1.3rem; background: var(--surface2); border-radius: 6px; }
  .differences { padding: 0.6rem 0.7rem; border: 1px solid var(--differs); border-radius: 6px; }
  .differences span { color: var(--text3); }
  input[type='checkbox'] { width: auto; }
  .disabled { margin: 0; color: var(--text2); }
  .actions .note { margin: 0; }
  label { display: flex; align-items: center; gap: 0.4rem; color: var(--text2); }
  input { width: 14rem; padding: 0.25rem 0.5rem; font-size: inherit; color: var(--text); background: var(--surface); border: 1px solid var(--border2); border-radius: 5px; }
  button { padding: 0.25rem 0.65rem; font-size: inherit; color: var(--text); background: var(--surface); border: 1px solid var(--border2); border-radius: 5px; cursor: pointer; }
  button:hover:not(:disabled) { border-color: var(--gold); }
  button:disabled { opacity: 0.55; cursor: default; }
  button.primary { background: var(--gold); border-color: var(--gold); color: var(--on-gold); font-weight: 600; }
  .error { margin: 0; color: var(--red); font-size: 0.82rem; }
  image { image-rendering: pixelated; }
  rect.word { fill: var(--word); }
  rect.char { fill: var(--char); }
  rect.differs { fill: var(--differs); stroke: #fff; stroke-width: 0.8; }
  text { fill: #fff; font: 700 9.5px Verdana, 'DejaVu Sans', sans-serif; }

  img { display: block; width: 100%; border-radius: 5px; }
  .plain { margin: 0.15rem 0; font-size: 0.78rem; font-family: monospace; word-break: break-word; }
  .note  { margin: 0.4rem 0 0; font-size: 0.8rem; color: var(--text3); }
</style>
