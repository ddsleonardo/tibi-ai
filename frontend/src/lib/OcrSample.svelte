<script lang="ts">
  import type { OcrSampleFrame, OcrSampleLine } from './api'

  export let frames: OcrSampleFrame[]

  const LINE = 13   // the game's line height, in pixels of the frame image

  const suspicious = (l: OcrSampleLine) => !l.has_timestamp && !l.is_continuation
  // Every line of a frame shares one scale, set by its longest line.
  const width = (f: OcrSampleFrame) =>
    Math.max(600, ...f.lines.map((l) => (l.segments?.at(-1)?.x_end ?? 0) + 6))
</script>

<div class="samples">
  <div class="legend">
    <strong>{frames.length} frames</strong>
    <span><i class="word"></i> word glyph</span>
    <span><i class="char"></i> character glyphs</span>
    <span>⚠ no game timestamp</span>
  </div>

  {#each frames as frame (frame.frame_no)}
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
        {#each frame.lines as line (line.y)}
          <div class="line">
            <span class="warn" title="No game timestamp">{suspicious(line) ? '⚠' : ''}</span>
            <svg viewBox="0 0 {w} {LINE * 2}" role="img" aria-label={line.text}>
              <svg width={w} height={LINE} viewBox="0 {(line.y ?? 0) - 1} {w} {LINE}">
                <image href={frame.frame_image_url} />
              </svg>
              {#each line.segments ?? [] as s (s.x_start)}
                <rect class={s.glyph} x={s.x_start - 1} y={LINE} width={s.x_end - s.x_start + 2} height={LINE - 1} rx="1.5" />
                <text x={s.x_start} y={LINE * 2 - 3.5} textLength={s.x_end - s.x_start} lengthAdjust="spacingAndGlyphs">{s.text}</text>
              {/each}
            </svg>
          </div>
        {/each}
      {/if}
    </section>
  {/each}
</div>

<style>
  .samples { display: flex; flex-direction: column; gap: 1.25rem; --word: #2563eb; --char: #c2410c; }
  .legend  { display: flex; flex-wrap: wrap; gap: 0.4rem 1.1rem; font-size: 0.8rem; color: var(--text2); }
  .legend i { display: inline-block; width: 0.8rem; height: 0.8rem; border-radius: 3px; vertical-align: -0.1rem; }
  i.word { background: var(--word); }
  i.char { background: var(--char); }

  h4 { margin: 0 0 0.4rem; font-size: 0.85rem; font-variant-numeric: tabular-nums; }
  h4 span { margin-left: 0.4rem; font-weight: 400; color: var(--text3); }
  .line { display: flex; align-items: center; gap: 0.3rem; padding: 0.2rem 0; border-top: 1px solid var(--border); }
  .warn { flex: 0 0 1rem; font-size: 0.8rem; color: var(--amber); }
  .line > svg { flex: 1; min-width: 0; display: block; }
  image { image-rendering: pixelated; }
  rect.word { fill: var(--word); }
  rect.char { fill: var(--char); }
  text { fill: #fff; font: 700 9.5px Verdana, 'DejaVu Sans', sans-serif; }

  img { display: block; width: 100%; border-radius: 5px; }
  .plain { margin: 0.15rem 0; font-size: 0.78rem; font-family: monospace; word-break: break-word; }
  .note  { margin: 0.4rem 0 0; font-size: 0.8rem; color: var(--text3); }
</style>
