<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type KillTimelineData } from './api'
  import CreatureSprite from './CreatureSprite.svelte'
  import FrameLightbox from './FrameLightbox.svelte'
  import { clock } from './videoInfo'

  export let name: string

  const ROW = 34, GAP = 8, AXIS = 22
  const BIN_STEPS  = [5, 10, 15, 20, 30, 60, 120, 300]
  const TICK_STEPS = [60, 120, 300, 600, 900, 1800, 3600]
  const MAX_ROWS = 10
  const OTHERS = 'Others'

  let data: KillTimelineData | null = null
  let width = 0
  let hover: number | null = null      // the bin under the pointer
  let frame = 0
  let watching = false

  onMount(async () => {
    data = await api.killTimeline(name).catch(() => null)
  })

  $: kills    = data?.kills ?? []
  $: duration = data?.duration_s || 1
  $: fps      = data?.fps ?? 60
  $: bin      = BIN_STEPS.find((s) => (width * s) / duration >= 7) ?? 600
  $: x        = (t: number) => (t / duration) * width
  $: tick     = TICK_STEPS.find((s) => x(s) >= 70) ?? 7200
  $: ticks    = Array.from({ length: Math.floor(duration / tick) + 1 }, (_, i) => i * tick)

  $: rows = (() => {
    const byName = new Map<string, number[]>()
    for (const k of kills) byName.set(k.creature, [...(byName.get(k.creature) ?? []), k.t])
    const all = [...byName].map(([creature, times]) => ({ creature, times })).sort((a, b) => b.times.length - a.times.length)
    const shown = all.length > MAX_ROWS
      ? [...all.slice(0, MAX_ROWS - 1), { creature: OTHERS, times: all.slice(MAX_ROWS - 1).flatMap((r) => r.times) }]
      : all
    return shown.map((r) => {
      const counts = new Map<number, number>()
      for (const t of r.times) counts.set(Math.floor(t / bin), (counts.get(Math.floor(t / bin)) ?? 0) + 1)
      return { ...r, counts }
    })
  })()
  // One scale for every row, so heights compare between creatures.
  $: top    = Math.max(1, ...rows.flatMap((r) => [...r.counts.values()]))
  $: height = rows.length * (ROW + GAP)

  $: inBin  = hover === null ? [] : rows.map((r) => ({ creature: r.creature, n: r.counts.get(hover!) ?? 0 })).filter((r) => r.n)
  $: idleAt = hover === null ? undefined : data?.idle.find((g) => g.start <= hover! * bin && g.end >= (hover! + 1) * bin)

  const span = (s: number) => (s < 60 ? `${Math.round(s)} s` : clock(s))
  const idleLabel = (g: { start: number; end: number }) =>
    g.start === 0 ? 'before the first kill' : g.end === duration ? 'after the last kill' : ''

  function timeAt(e: MouseEvent): number {
    const box = (e.currentTarget as Element).getBoundingClientRect()
    return Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)) * duration
  }

  function watch(t: number) {
    frame = Math.round(t * fps)
    watching = true
  }

  function stepKill(dir: 1 | -1) {
    const frames = kills.map((k) => Math.round(k.t * fps))
    const to = dir === 1 ? frames.find((f) => f > frame) : frames.findLast((f) => f < frame)
    if (to !== undefined) frame = to
  }
</script>

{#if kills.length}
  <section>
    <div class="head">
      <h2>Kills over time</h2>
      <p>Each bar is {span(bin)}, the tallest is {top} kill{top === 1 ? '' : 's'}. Click to see the video there.</p>
    </div>

    <div class="plot">
      <div class="names">
        {#each rows as r (r.creature)}
          <div class="name" style="height:{ROW}px;margin-bottom:{GAP}px">
            {#if r.creature !== OTHERS}<CreatureSprite name={r.creature} size={28} />{/if}
            <span title={r.creature}>{r.creature}</span>
          </div>
        {/each}
      </div>

      <div class="chart" bind:clientWidth={width}>
        <!-- The stretches listed below open the same viewer from the keyboard. -->
        <!-- svelte-ignore a11y_click_events_have_key_events -->
        <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
        <svg {width} height={height + AXIS} role="img" aria-label="Kills of each creature through the video"
             on:mousemove={(e) => (hover = Math.floor(timeAt(e) / bin))}
             on:mouseleave={() => (hover = null)}
             on:click={(e) => watch(timeAt(e))}>
          <rect class="hit" {width} height={height + AXIS} />
          {#each data?.idle ?? [] as g (g.start)}
            <rect class="idle" x={x(g.start)} width={x(g.end - g.start)} {height} />
          {/each}
          {#if hover !== null}<rect class="hover" x={x(hover * bin)} width={x(bin)} {height} />{/if}
          {#each rows as r, i (r.creature)}
            {@const base = i * (ROW + GAP) + ROW}
            <line class="axis" x1="0" x2={width} y1={base + 0.5} y2={base + 0.5} />
            {#each [...r.counts] as [b, n] (b)}
              {@const h = Math.max(3, (n / top) * ROW)}
              <rect class="bar" x={x(b * bin) + 1} y={base - h} width={Math.max(1, x(bin) - 2)} height={h} rx="1.5" />
            {/each}
          {/each}
          {#each ticks as t (t)}
            <text x={x(t)} y={height + 15} text-anchor={t === 0 ? 'start' : x(t) > width - 25 ? 'end' : 'middle'}>{clock(t)}</text>
          {/each}
        </svg>

        {#if hover !== null}
          <div class="tip" class:left={x(hover * bin) > width / 2} style="--x:{x((hover + 0.5) * bin)}px">
            <span class="when">{clock(hover * bin)} to {clock(Math.min((hover + 1) * bin, duration))}</span>
            {#each inBin as r (r.creature)}
              <span><strong>{r.n}</strong> {r.creature}</span>
            {:else}
              <span>{idleAt ? `No kills for ${span(idleAt.end - idleAt.start)}` : 'No kills'}</span>
            {/each}
          </div>
        {/if}
      </div>
    </div>

    <div class="lulls">
      {#if data?.idle.length}
        <span><i></i>No kills for 30 s or more:</span>
        {#each data.idle as g (g.start)}
          <button title="See the video there" on:click={() => watch(g.start)}>
            {clock(g.start)} to {clock(g.end)} <em>{span(g.end - g.start)}{idleLabel(g) ? ` ${idleLabel(g)}` : ''}</em>
          </button>
        {/each}
      {:else}
        <span>Never 30 s without a kill.</span>
      {/if}
    </div>
  </section>
{/if}

{#if watching}
  <FrameLightbox {name} bind:frame max={Math.floor(duration * fps) - 1} item="kill" onItem={stepKill} onClose={() => (watching = false)}>
    · {clock(frame / fps)} of {clock(duration)}
  </FrameLightbox>
{/if}

<style>
  section { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 1rem 1.1rem; margin-top: 1.1rem; }
  .head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 0.2rem 1rem; margin-bottom: 0.8rem; }
  h2 { margin: 0; font-size: 1rem; font-weight: 650; }
  .head p { margin: 0; font-size: 0.8rem; color: var(--text3); }

  .plot { display: grid; grid-template-columns: minmax(6rem, 13rem) minmax(0, 1fr); gap: 1rem; }
  .name { display: flex; align-items: center; gap: 0.5rem; font-size: 0.86rem; min-width: 0; }
  .name span:last-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

  .chart { position: relative; min-width: 0; }
  svg { display: block; cursor: pointer; }
  .hit   { fill: transparent; }
  .idle  { fill: var(--text3); opacity: 0.22; }
  .hover { fill: var(--text); opacity: 0.1; }
  .bar   { fill: var(--blue); }
  .axis  { stroke: var(--border); }
  text   { fill: var(--text3); font-size: 11px; font-variant-numeric: tabular-nums; }

  .tip { position: absolute; top: 0; left: calc(var(--x) + 12px); z-index: 5; pointer-events: none; white-space: nowrap;
         display: flex; flex-direction: column; gap: 0.1rem; padding: 0.45rem 0.65rem; font-size: 0.8rem; color: var(--text2);
         background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px; }
  .tip.left { transform: translateX(calc(-100% - 24px)); }
  .tip strong { color: var(--text); }
  .when { color: var(--text3); font-variant-numeric: tabular-nums; }

  .lulls { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem 0.6rem; margin-top: 0.7rem; font-size: 0.82rem; color: var(--text2); }
  .lulls i { display: inline-block; width: 0.8rem; height: 0.8rem; margin-right: 0.4rem; vertical-align: -0.1rem; border-radius: 2px;
             background: var(--text3); opacity: 0.4; }
  .lulls button { padding: 0.2rem 0.55rem; background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px;
                  color: var(--text); font: inherit; font-variant-numeric: tabular-nums; cursor: pointer; }
  .lulls button:hover { border-color: var(--text3); }
  .lulls em { font-style: normal; color: var(--text3); }
</style>
