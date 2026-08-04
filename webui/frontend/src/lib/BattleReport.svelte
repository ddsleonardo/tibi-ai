<script lang="ts">
  import { onMount } from 'svelte'
  import {
    api, type BattleReportData, type PlayerReport, type AttributionItem,
    type CritRow, type CharmProc, type DistData, type DamageInstance,
  } from './api'
  import Plot from './charts/Plot.svelte'
  import BarRows from './charts/BarRows.svelte'
  import StatTiles from './charts/StatTiles.svelte'
  import { areaTraces, boxTraces, histTraces, barTraces, COLORWAY, TYPE_LABEL, type BarRow } from './charts/theme'

  export let name: string
  export let onClose: () => void

  let base: BattleReportData | null = null   // full hunt — drives the timeline
  let view: BattleReportData | null = null   // current window — drives everything else
  let loading = true
  let error = ''
  let tab: 'overview' | 'loot' | 'frames' | number = 'overview'
  let windowRange: { start: number; end: number } | null = null
  let refetching = false
  let debounce: ReturnType<typeof setTimeout>

  // ── Frame viewer ────────────────────────────────────────────────────────────
  let instances: DamageInstance[] = []
  let instLoaded = false
  let instLoading = false
  let instErr = ''
  let selFrame: number | null = null
  let filterText = ''
  let jumpVal = ''
  let fitFrame = true   // inline: fit-to-width vs. 1:1 original pixels
  let lightbox = false  // fullscreen frame viewer
  let lbZoom = false    // 1:1 zoom inside the lightbox

  function onLightboxKey(e: KeyboardEvent) {
    if (!lightbox) return
    switch (e.key) {
      case 'Escape':     lightbox = false; break
      case 'ArrowLeft':  stepVideoFrame(e.shiftKey ? -10 : -1); break
      case 'ArrowRight': stepVideoFrame(e.shiftKey ? 10 : 1); break
      case 'ArrowUp':    e.preventDefault(); stepFrame(-1); break
      case 'ArrowDown':  e.preventDefault(); stepFrame(1); break
    }
  }

  // ── Dataframe-style columns / sort / per-column filters ─────────────────────
  type ColKey = 'frame' | 'game_time' | 'player' | 'creature' | 'source' | 'amount' | 'mods'
  interface Col { key: ColKey; label: string; num: boolean; cls: string; width: string; ph: string }
  const COLS: Col[] = [
    { key: 'frame',     label: 'frame',    num: true,  cls: 'mono',     width: '64px',  ph: '>1000' },
    { key: 'game_time', label: 'time',     num: false, cls: 'mono',     width: '80px',  ph: '03:5' },
    { key: 'player',    label: 'player',   num: false, cls: '',         width: '',      ph: 'name' },
    { key: 'creature',  label: 'creature', num: false, cls: 'creature', width: '',      ph: 'name' },
    { key: 'source',    label: 'source',   num: false, cls: '',         width: '',      ph: 'spell' },
    { key: 'amount',    label: 'dmg',      num: true,  cls: 'num mono', width: '66px',  ph: '>500' },
    { key: 'mods',      label: 'mods',     num: false, cls: 'mods',     width: '108px', ph: 'crit' },
  ]
  let colFilters: Record<string, string> = {}
  let sortKey: ColKey | null = null
  let sortDir: 1 | -1 = 1

  function toggleSort(key: ColKey) {
    if (sortKey !== key) { sortKey = key; sortDir = 1 }
    else if (sortDir === 1) { sortDir = -1 }
    else { sortKey = null; sortDir = 1 }
  }

  function clearView() {
    filterText = ''; colFilters = {}; sortKey = null; sortDir = 1
  }

  function cellText(r: DamageInstance, key: ColKey): string {
    switch (key) {
      case 'frame':     return String(r.frame)
      case 'game_time': return r.game_time ?? '—'
      case 'player':    return r.player
      case 'creature':  return r.creature ?? '—'
      case 'source':    return r.source || '—'
      case 'amount':    return n(r.amount)
      case 'mods':      return r.mods + (r.kill ? (r.mods !== '—' ? ', kill' : 'kill') : '')
    }
  }

  function matchCol(r: DamageInstance, col: Col, q: string): boolean {
    q = q.trim()
    if (!q) return true
    if (col.num) {
      const m = q.match(/^(>=|<=|>|<|=)?\s*(-?\d+(?:\.\d+)?)$/)
      if (m) {
        const val = r[col.key] as number
        const num = parseFloat(m[2])
        switch (m[1]) {
          case '>':  return val > num
          case '<':  return val < num
          case '>=': return val >= num
          case '<=': return val <= num
          default:   return val === num
        }
      }
      return String(r[col.key]).includes(q)
    }
    return cellText(r, col.key).toLowerCase().includes(q.toLowerCase())
  }

  async function loadInstances() {
    instLoading = true
    instErr = ''
    try {
      const r = await api.instances(name, windowRange ?? undefined)
      instances = r.ready ? r.rows : []
      if (!r.ready) instErr = r.reason ?? 'No instance data.'
      if (instances.length && (selFrame == null ||
          !instances.some((x) => x.frame === selFrame))) {
        selFrame = instances[0].frame
      }
    } catch (e) {
      instErr = e instanceof Error ? e.message : String(e)
    } finally {
      instLoading = false
      instLoaded = true
    }
  }

  function openFrames() {
    tab = 'frames'
    if (!instLoaded) loadInstances()
  }

  $: hasActiveView = !!(filterText.trim() || sortKey
    || COLS.some((c) => (colFilters[c.key] ?? '').trim()))

  $: filtered = (() => {
    let rows = instances
    const gf = filterText.trim().toLowerCase()
    const activeCols = COLS.filter((c) => (colFilters[c.key] ?? '').trim())
    if (gf || activeCols.length) {
      rows = rows.filter((r) =>
        (!gf
          || (r.creature ?? '').toLowerCase().includes(gf)
          || r.source.toLowerCase().includes(gf)
          || r.player.toLowerCase().includes(gf)
          || String(r.frame).includes(gf))
        && activeCols.every((c) => matchCol(r, c, colFilters[c.key])))
    }
    if (sortKey) {
      const key = sortKey, dir = sortDir
      rows = [...rows].sort((a, b) => {
        const av = a[key], bv = b[key]
        if (av == null && bv == null) return 0
        if (av == null) return 1
        if (bv == null) return -1
        const c = typeof av === 'number' && typeof bv === 'number'
          ? av - bv : String(av).localeCompare(String(bv))
        return c * dir
      })
    }
    return rows
  })()

  $: selRow = selFrame != null
    ? instances.find((r) => r.frame === selFrame) ?? null
    : null

  // ── Virtual scrolling ───────────────────────────────────────────────────────
  // Rendering all ~6k rows at once freezes the browser for tens of seconds, so
  // only the visible slice is in the DOM; spacer rows hold the scroll height.
  const ROW_H = 28
  let scrollEl: HTMLDivElement | undefined
  let scrollTop = 0
  let viewH = 420
  let prevSig = ''
  $: total = filtered.length
  $: vStart = Math.max(0, Math.floor(scrollTop / ROW_H) - 6)
  $: vEnd = Math.min(total, vStart + Math.ceil(viewH / ROW_H) + 12)
  $: visRows = filtered.slice(vStart, vEnd)
  $: padTop = vStart * ROW_H
  $: padBottom = Math.max(0, (total - vEnd) * ROW_H)
  // Any change to the filter/sort view resets the scroll to the top.
  $: viewSig = `${filterText}|${JSON.stringify(colFilters)}|${sortKey}|${sortDir}`
  $: if (viewSig !== prevSig) {
    prevSig = viewSig
    scrollTop = 0
    if (scrollEl) scrollEl.scrollTop = 0
  }
  let scrollRaf = 0
  function onScroll(e: Event) {
    const el = e.currentTarget as HTMLDivElement
    if (scrollRaf) return
    scrollRaf = requestAnimationFrame(() => {
      scrollRaf = 0
      scrollTop = el.scrollTop
    })
  }

  function selectAndScroll(frame: number) {
    selFrame = frame
    const idx = filtered.findIndex((r) => r.frame === frame)
    if (idx === -1 || !scrollEl) return
    const top = idx * ROW_H, bottom = top + ROW_H
    if (top < scrollTop) scrollEl.scrollTop = top
    else if (bottom > scrollTop + viewH) scrollEl.scrollTop = bottom - viewH
  }

  // Step between damage instances (table rows).
  function stepFrame(dir: 1 | -1) {
    if (!filtered.length) return
    const idx = filtered.findIndex((r) => r.frame === selFrame)
    const next = idx === -1 ? 0 : Math.min(Math.max(idx + dir, 0), filtered.length - 1)
    selectAndScroll(filtered[next].frame)
  }

  // Step raw video frames (± delta), independent of the table.
  function stepVideoFrame(delta: number) {
    if (selFrame == null) return
    const max = base?.meta?.fmax ?? selFrame + Math.abs(delta)
    selFrame = Math.max(0, Math.min(selFrame + delta, max))
  }

  function doJump() {
    const f = parseInt(jumpVal, 10)
    if (!Number.isNaN(f)) selFrame = f
  }

  onMount(async () => {
    try {
      base = await api.report(name)
      view = base
      if (!base.ready) error = base.reason ?? 'Report not available.'
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    } finally {
      loading = false
    }
  })

  // ── Time-range brush ───────────────────────────────────────────────────────
  function onRelayout(e: any) {
    if (!base) return
    const arr = e['xaxis.range'] as [number, number] | undefined
    let s = e['xaxis.range[0]'] ?? arr?.[0]
    let en = e['xaxis.range[1]'] ?? arr?.[1]
    if (e['xaxis.autorange'] || s == null || en == null) { clearWindow(); return }
    s = Math.max(Math.round(s), base.meta.fmin)
    en = Math.min(Math.round(en), base.meta.fmax)
    if (s <= base.meta.fmin && en >= base.meta.fmax) { clearWindow(); return }
    windowRange = { start: s, end: en }
    clearTimeout(debounce)
    debounce = setTimeout(refetch, 350)
  }

  function clearWindow() {
    clearTimeout(debounce)
    if (!windowRange) return
    windowRange = null
    view = base
    if (instLoaded) loadInstances()
  }

  async function refetch() {
    if (!windowRange) return
    refetching = true
    try {
      const r = await api.report(name, windowRange)
      if (r.ready) view = r
    } catch { /* keep previous view */ } finally {
      refetching = false
    }
    if (instLoaded) loadInstances()
  }

  // ── Derived (stable across window refetches — depend only on `base`) ─────────
  $: timelineData = base?.ready ? areaTraces(base.timeline) : []
  $: timelineLayout = {
    height: 300, showlegend: true,
    legend: { orientation: 'h', y: 1.12, font: { size: 11 } },
    margin: { l: 60, r: 14, t: 30, b: 44 },
    xaxis: { title: '', rangeslider: { thickness: 0.12 }, tickangle: 0, showticklabels: false },
    yaxis: { title: 'Damage' },
    hovermode: 'x unified',
  }

  // ── Formatting helpers ──────────────────────────────────────────────────────
  const n = (x: number) => x.toLocaleString()
  const pct = (x: number) => `${(x * 100).toFixed(1)}%`

  function fmtDuration(secs: number | null): string {
    if (!secs) return '—'
    const h = Math.floor(secs / 3600), m = Math.floor((secs % 3600) / 60), s = secs % 60
    return h ? `${h}h ${m}m ${s}s` : `${m}m ${s}s`
  }

  // ── Bar-row builders ────────────────────────────────────────────────────────
  function attributionRows(items: AttributionItem[]): BarRow[] {
    const max = Math.max(...items.map((i) => i.count), 1)
    return items.map((i) => ({
      label: i.name, type: i.type, frac: i.count / max,
      valMain: n(i.count), valSub: `${i.pct.toFixed(1)}%`,
      tip: `<b>${i.name}</b> · ${TYPE_LABEL[i.type] ?? i.type}<br>${n(i.count)} casts · ${i.pct.toFixed(1)}% of total`,
    }))
  }

  function critRows(rows: CritRow[]): BarRow[] {
    const max = Math.max(...rows.map((r) => r.rate), 0.0001)
    return rows.map((r) => ({
      label: r.name, type: r.type, frac: r.rate / max,
      valMain: pct(r.rate), valSub: `n=${n(r.count)}`,
      tip: `<b>${r.name}</b><br>${pct(r.rate)} crit · n=${n(r.count)}`,
    }))
  }

  function charmRows(rows: CharmProc[]): BarRow[] {
    const max = Math.max(...rows.map((r) => r.rate), 0.0001)
    return rows.map((r) => ({
      label: r.charm, type: 'charm', frac: r.rate / max,
      valMain: pct(r.rate), valSub: `${n(r.num)}/${n(r.denom)}`,
      tip: `<b>${r.charm}</b> <span class="muted">on ${r.creature}</span><br>${pct(r.rate)} <span class="muted">· ${n(r.num)} / ${n(r.denom)} ${r.unit}</span>`,
    }))
  }

  function shareRows(share: { player: string; damage: number; pct: number }[]): BarRow[] {
    const max = Math.max(...share.map((s) => s.damage), 1)
    return share.map((s, i) => ({
      label: s.player, type: 'spell', color: COLORWAY[i % COLORWAY.length],
      frac: s.damage / max, valMain: n(s.damage), valSub: `${s.pct.toFixed(1)}%`,
      tip: `<b>${s.player}</b><br>${n(s.damage)} damage · ${s.pct.toFixed(1)}%`,
    }))
  }

  function killRows(kills: { creature: string; kills: number }[]): BarRow[] {
    const top = kills.slice(0, 14)
    const max = Math.max(...top.map((k) => k.kills), 1)
    return top.map((k) => ({
      label: k.creature, type: 'creature', frac: k.kills / max,
      valMain: n(k.kills),
      tip: `<b>${k.creature}</b><br>${n(k.kills)} kills`,
    }))
  }

  function recoveryTiles(p: PlayerReport) {
    const t: { k: string; v: string }[] = []
    if (p.recovery.hp_total) t.push({ k: 'hp leech / min', v: n(Math.round(p.recovery.hp_per_min)) })
    if (p.recovery.mana_total) t.push({ k: 'mana leech / min', v: n(Math.round(p.recovery.mana_per_min)) })
    return t
  }

  // ── Distribution plots ──────────────────────────────────────────────────────
  const DIST_ORDER = ['src_all', 'cast_avg', 'cast_total', 'targets', 'targets_avg', 'creature_all', 'elem'] as const
  const DIST_META: Record<string, { title: string; note: string }> = {
    src_all: { title: 'Damage per source · all instances', note: 'Every individual hit, per spell/rune.' },
    cast_avg: { title: 'Damage per source · per cast (average)', note: 'Each point is one cast, valued at its average damage across all targets hit.' },
    cast_total: { title: 'Damage per source · per cast (total)', note: 'Each point is one cast, valued at its total damage across all targets hit.' },
    targets: { title: 'Targets hit per cast', note: 'Distribution of how many creatures each cast hit.' },
    targets_avg: { title: 'Average targets hit per spell', note: 'Mean number of creatures each cast of a spell/rune hits.' },
    creature_all: { title: 'Damage per creature · all instances', note: 'Every individual hit. Box = quartiles, whiskers = 1.5·IQR, points = each hit.' },
    elem: { title: 'Elemental-corrected damage per creature', note: "Each hit divided by the creature's resistance to the spell's element, so creatures are comparable regardless of resistance." },
  }

  function distPlot(dist: DistData): { data: any[]; layout: Record<string, any>; height: number } {
    if (dist.kind === 'bar') {
      return {
        data: barTraces(dist), height: 340,
        layout: { showlegend: false, yaxis: { title: dist.yaxis ?? 'Average' } },
      }
    }
    if (dist.kind === 'histogram') {
      const { traces, maxT } = histTraces(dist)
      return {
        data: traces, height: 340,
        layout: {
          barmode: 'group', showlegend: true,
          legend: { font: { size: 10 }, bgcolor: 'rgba(0,0,0,0)' },
          margin: { l: 54, r: 14, t: 10, b: 44 },
          xaxis: { title: dist.xaxis ?? 'Targets hit', dtick: 1, tick0: 1, tickangle: 0, range: [0.5, maxT + 0.5] },
          yaxis: { title: dist.yaxis ?? '% of casts' },
        },
      }
    }
    return {
      data: boxTraces(dist), height: 380,
      layout: { yaxis: { title: dist.yaxis ?? 'Damage' } },
    }
  }

  $: player = typeof tab === 'number' && view?.ready ? view.players[tab] : null
</script>

<svelte:window on:keydown={onLightboxKey} />

{#if lightbox && selFrame != null}
  <div class="lightbox">
    <button class="lb-backdrop" aria-label="Close" on:click={() => (lightbox = false)}></button>
    <button class="lb-close" title="Close (Esc)" on:click={() => (lightbox = false)}>✕</button>
    <button class="lb-imgbtn" class:zoomed={lbZoom} on:click={() => (lbZoom = !lbZoom)}
            title={lbZoom ? 'Fit to screen' : 'View 1:1'}>
      <img class="lb-img" class:zoom={lbZoom} src={api.frameUrl(name, selFrame)} alt="frame {selFrame}" />
    </button>
    <div class="lb-nav">
      <button title="Previous hit (↑)" on:click={() => stepFrame(-1)}>⏮</button>
      <button title="Previous frame (←, Shift = −10)" on:click={() => stepVideoFrame(-1)}>‹</button>
      <span class="lb-cap">
        frame {selFrame}{#if selRow} · {selRow.player} → {selRow.creature ?? '—'} · {n(selRow.amount)}{#if selRow.source} · {selRow.source}{/if}{/if}
      </span>
      <button title="Next frame (→, Shift = +10)" on:click={() => stepVideoFrame(1)}>›</button>
      <button title="Next hit (↓)" on:click={() => stepFrame(1)}>⏭</button>
    </div>
  </div>
{/if}

<div class="report-overlay">
  <header class="rep-head">
    <div class="head-main">
      <p class="eyebrow">tibi-ai · battle analysis</p>
      <h1>{view?.meta?.title ?? name}</h1>
      {#if view?.ready}
        <p class="meta">
          {view.meta.t_start} → {view.meta.t_end} ({fmtDuration(view.meta.duration_s)})
          {#if windowRange}<span class="win">· windowed{refetching ? ' …' : ''}</span>{/if}
        </p>
      {/if}
    </div>
    <div class="head-actions">
      {#if windowRange}
        <button class="btn ghost" on:click={clearWindow}>Reset range</button>
      {/if}
      <button class="btn" on:click={onClose}>Close ✕</button>
    </div>
  </header>

  {#if loading}
    <div class="state">Loading report…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if view?.ready}
    <nav class="tabs">
      <button class="tab" class:active={tab === 'overview'} on:click={() => (tab = 'overview')}>Overview</button>
      {#each view.players as p, i}
        <button class="tab" class:active={tab === i} on:click={() => (tab = i)}>{p.name}</button>
      {/each}
      <button class="tab" class:active={tab === 'frames'} on:click={openFrames}>Frames</button>
      {#if view.loot.length}
        <button class="tab" class:active={tab === 'loot'} on:click={() => (tab = 'loot')}>Loot</button>
      {/if}
    </nav>

    <!-- ── Overview ─────────────────────────────────────────────────────────── -->
    {#if tab === 'overview'}
      <section class="grid">
        <StatTiles tiles={view.overview.tiles} />
        <div class="card wide">
          <h2>Damage over time</h2>
          <p class="cnote">Stacked damage per player across the hunt. Drag the slider or box-select to focus a window — every stat below updates.</p>
          {#if timelineData.length}
            <Plot data={timelineData} layout={timelineLayout} height={300} {onRelayout} />
          {/if}
        </div>
        <div class="card">
          <h2>Damage share</h2>
          <p class="cnote">Total damage per player{windowRange ? ' (windowed)' : ''}.</p>
          <BarRows rows={shareRows(view.overview.damage_share)} />
        </div>
        {#if view.kills.per_creature.length}
          <div class="card">
            <h2>Kills per creature</h2>
            <p class="cnote">Confirmed kills{windowRange ? ' in window' : ''} (top 14).</p>
            <BarRows rows={killRows(view.kills.per_creature)} />
          </div>
        {/if}
      </section>

    <!-- ── Per player ───────────────────────────────────────────────────────── -->
    {:else if player}
      <section class="grid">
        <StatTiles tiles={[...player.tiles, ...recoveryTiles(player)]} />

        <div class="card">
          <h2>Damage attribution</h2>
          <p class="cnote">Number of casts per source, tagged with its most likely origin. Runes are only attributable for the main character.</p>
          <BarRows rows={attributionRows(player.attribution.items)} />
        </div>

        {#if player.crit_source}
          <div class="card">
            <h2>Crit rate per source</h2>
            <p class="cnote">Share of hits that critically hit, per spell/rune. Excludes kills and charm procs.</p>
            <BarRows rows={critRows(player.crit_source)} />
          </div>
        {/if}
        {#if player.crit_creature}
          <div class="card">
            <h2>Crit rate per creature</h2>
            <p class="cnote">Share of hits against each creature that critically hit.</p>
            <BarRows rows={critRows(player.crit_creature)} />
          </div>
        {/if}
        {#if player.charm_procs}
          <div class="card">
            <h2>Charm proc rate</h2>
            <p class="cnote">Per charm+creature. Hit-proc charms: charm hits ÷ (base hits + charm kills). Low/savage blow: procs ÷ casts.</p>
            <BarRows rows={charmRows(player.charm_procs)} />
          </div>
        {/if}

        {#each DIST_ORDER as key}
          {#if player.dist[key]}
            {@const dp = distPlot(player.dist[key]!)}
            <div class="card wide">
              <h2>{DIST_META[key].title}</h2>
              <p class="cnote">{DIST_META[key].note}</p>
              <Plot data={dp.data} layout={dp.layout} height={dp.height} />
            </div>
          {/if}
        {/each}
      </section>

    <!-- ── Frames ───────────────────────────────────────────────────────────── -->
    {:else if tab === 'frames'}
      <section class="frames-layout">
        <div class="card frames-table-card">
          <div class="frames-table-head">
            <h2>Damage instances <span class="fcount">{filtered.length.toLocaleString()}{filtered.length !== instances.length ? ` / ${instances.length.toLocaleString()}` : ''}{windowRange ? ' · windowed' : ''}</span></h2>
            <div class="head-tools">
              <input class="frame-filter" type="text" placeholder="search all columns…" bind:value={filterText} />
              {#if hasActiveView}
                <button class="btn ghost small" on:click={clearView}>Clear</button>
              {/if}
            </div>
          </div>
          {#if instLoading}
            <div class="state">Loading instances…</div>
          {:else if instErr}
            <div class="state err">{instErr}</div>
          {:else}
            <div class="frames-scroll" bind:this={scrollEl} bind:clientHeight={viewH} on:scroll={onScroll}>
              <table>
                <thead>
                  <tr class="head-row">
                    {#each COLS as c}
                      <th class={c.cls} style={c.width ? `width:${c.width}` : ''}
                          class:sorted={sortKey === c.key} on:click={() => toggleSort(c.key)}>
                        <span class="th-label">{c.label}</span>
                        <span class="sort-ind">{sortKey === c.key ? (sortDir === 1 ? '▲' : '▼') : '⇅'}</span>
                      </th>
                    {/each}
                  </tr>
                  <tr class="filter-row">
                    {#each COLS as c}
                      <th>
                        <input class="col-filter" type="text" placeholder={c.ph}
                               bind:value={colFilters[c.key]} />
                      </th>
                    {/each}
                  </tr>
                </thead>
                <tbody>
                  {#if filtered.length === 0}
                    <tr class="spacer"><td colspan={COLS.length} class="empty-cell">No rows match the filters.</td></tr>
                  {:else}
                    <tr class="spacer" style="height:{padTop}px"><td colspan={COLS.length}></td></tr>
                    {#each visRows as r}
                      <tr class:sel={r.frame === selFrame} class:killrow={r.kill}
                          on:click={() => (selFrame = r.frame)}>
                        {#each COLS as c}
                          <td class={c.cls}>{cellText(r, c.key)}</td>
                        {/each}
                      </tr>
                    {/each}
                    <tr class="spacer" style="height:{padBottom}px"><td colspan={COLS.length}></td></tr>
                  {/if}
                </tbody>
              </table>
            </div>
          {/if}
        </div>

        <div class="frames-viewer">
          <div class="viewer-controls">
            <div class="btn-group" title="Step between damage instances">
              <button class="btn" on:click={() => stepFrame(-1)} disabled={!filtered.length}>‹ hit</button>
              <button class="btn" on:click={() => stepFrame(1)} disabled={!filtered.length}>hit ›</button>
            </div>
            <div class="btn-group" title="Step one video frame">
              <button class="btn" on:click={() => stepVideoFrame(-1)} disabled={selFrame == null}>−1</button>
              <button class="btn" on:click={() => stepVideoFrame(1)} disabled={selFrame == null}>+1</button>
            </div>
            <button class="btn" on:click={() => (fitFrame = !fitFrame)}
                    title="Toggle fit-to-width / original 1:1 pixels">
              {fitFrame ? '1:1' : 'Fit'}
            </button>
            <button class="btn" on:click={() => { lightbox = true; lbZoom = false }}
                    disabled={selFrame == null} title="Expand (fullscreen)">⛶ Expand</button>
            <div class="jump">
              <input type="number" placeholder="frame #" bind:value={jumpVal}
                     on:keydown={(e) => e.key === 'Enter' && doJump()} />
              <button class="btn" on:click={doJump}>Go</button>
            </div>
          </div>
          {#if selFrame != null}
            <div class="frame-img-wrap" class:actual={!fitFrame}>
              <img class="frame-img" class:actual={!fitFrame}
                   src={api.frameUrl(name, selFrame)} alt="frame {selFrame}" />
            </div>
            <div class="frame-caption">
              <span class="mono">frame {selFrame}</span>
              {#if selRow}
                <span class="sep">·</span>
                <span class="mono">{selRow.game_time ?? '—'}</span>
                <span class="sep">·</span>
                <span>{selRow.player} → {selRow.creature ?? '—'}</span>
                <span class="sep">·</span>
                <span class="amt">{n(selRow.amount)}</span>
                {#if selRow.source}<span class="src">{selRow.source}</span>{/if}
              {/if}
            </div>
          {:else}
            <div class="state">Select a row to view its frame.</div>
          {/if}
        </div>
      </section>

    <!-- ── Loot ─────────────────────────────────────────────────────────────── -->
    {:else if tab === 'loot'}
      <section class="loot-grid">
        {#each view.loot as c}
          <div class="card loot-card">
            <h2>{c.creature} <span class="kills">{c.kills} kills</span></h2>
            <div class="tbl-scroll">
              <table>
                <thead><tr><th>item</th><th>drops</th><th>rate</th><th>avg</th><th>total</th></tr></thead>
                <tbody>
                  {#each c.items as it}
                    <tr>
                      <td class="item">{it.item}</td>
                      <td>{it.drops}</td>
                      <td>{(it.drop_rate * 100).toFixed(1)}%</td>
                      <td>{it.avg_count.toFixed(2)}</td>
                      <td>{n(it.total)}</td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
          </div>
        {/each}
      </section>
    {/if}
  {/if}
</div>

<style>
  .report-overlay {
    position: fixed; inset: 0; z-index: 3000; overflow-y: auto;
    background: var(--bg); color: var(--text);
    padding: 1.25rem 1.5rem 4rem;
  }
  .rep-head {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.5rem;
  }
  .eyebrow {
    font-family: var(--mono, ui-monospace, monospace); font-size: 0.68rem;
    letter-spacing: 0.12em; text-transform: uppercase; color: var(--text3); margin: 0 0 0.35rem;
  }
  h1 { font-size: 1.5rem; margin: 0 0 0.3rem; letter-spacing: -0.02em; font-weight: 650; }
  .meta { font-family: var(--mono, ui-monospace, monospace); font-size: 0.8rem; color: var(--text2); margin: 0; }
  .win { color: var(--amber); }
  .head-actions { display: flex; gap: 0.5rem; }
  .btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); cursor: pointer; font-size: 0.8rem; padding: 0.35rem 0.75rem;
  }
  .btn:hover { border-color: var(--text3); }
  .btn.ghost { background: transparent; color: var(--text2); }

  .state { padding: 3rem 0; text-align: center; color: var(--text2); font-family: var(--mono, monospace); }
  .state.err { color: var(--red); }

  .tabs {
    display: flex; gap: 0.25rem; flex-wrap: wrap;
    border-bottom: 1px solid var(--border); margin: 0.75rem 0 1.25rem;
  }
  .tab {
    background: transparent; border: none; border-bottom: 2px solid transparent;
    color: var(--text2); cursor: pointer; font-size: 0.85rem; font-weight: 500;
    padding: 0.5rem 0.85rem;
  }
  .tab:hover { color: var(--text); }
  .tab.active { color: var(--text); border-bottom-color: var(--blue); }

  .grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
    gap: 1rem; align-items: start;
  }
  .grid :global(.tiles) { grid-column: 1 / -1; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }
  .card.wide { grid-column: 1 / -1; }
  .card h2 { font-size: 0.95rem; margin: 0 0 0.15rem; font-weight: 600; }
  .cnote { font-size: 0.72rem; color: var(--text3); margin: 0 0 0.85rem; }

  /* ── Frame viewer ─────────────────────────────────────────────────────── */
  .frames-layout {
    display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
    gap: 1rem; align-items: start;
  }
  @media (max-width: 900px) { .frames-layout { grid-template-columns: 1fr; } }

  .frames-table-card { padding: 0.9rem 1rem 1rem; display: flex; flex-direction: column; min-height: 0; }
  .frames-table-head { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; flex-wrap: wrap; margin-bottom: 0.6rem; }
  .frames-table-head h2 { margin: 0; }
  .fcount { color: var(--text3); font-weight: 400; font-size: 0.72rem; font-family: var(--mono, monospace); margin-left: 0.35rem; }
  .head-tools { display: flex; align-items: center; gap: 0.5rem; flex: 1 1 220px; justify-content: flex-end; }
  .btn.small { font-size: 0.72rem; padding: 0.25rem 0.55rem; }
  .frame-filter {
    flex: 0 1 260px; min-width: 140px;
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); font-size: 0.76rem; padding: 0.3rem 0.55rem;
  }
  .frames-scroll { overflow: auto; height: 70vh; border-top: 1px solid var(--border);
    /* Manual virtualization resizes spacer rows on scroll; the browser's scroll
       anchoring fights that and causes runaway scrolling — opt out of both it
       and scroll chaining into the report overlay. */
    overflow-anchor: none; overscroll-behavior: contain; }
  .frames-scroll * { overflow-anchor: none; }
  /* separate/0 spacing keeps each row an exact 28px so ROW_H stays in sync. */
  .frames-scroll table { table-layout: fixed; border-collapse: separate; border-spacing: 0; }

  /* Two sticky header rows: labels (sortable) + per-column filters. */
  .frames-scroll thead th { position: sticky; background: var(--surface); z-index: 2; box-sizing: border-box; }
  .frames-scroll thead tr.head-row th { top: 0; height: 26px; cursor: pointer; user-select: none; }
  .frames-scroll thead tr.head-row th:hover { color: var(--text); background: var(--surface2); }
  .frames-scroll thead tr.head-row th.sorted { color: var(--text); }
  .frames-scroll .th-label { margin-right: 3px; }
  .frames-scroll .sort-ind { font-size: 0.6rem; opacity: 0.35; }
  .frames-scroll thead tr.head-row th.sorted .sort-ind { opacity: 1; color: var(--blue); }
  .frames-scroll thead tr.filter-row th { top: 26px; padding: 2px 4px; z-index: 2; }
  .col-filter {
    width: 100%; box-sizing: border-box; background: var(--surface2);
    border: 1px solid var(--border); border-radius: 4px; color: var(--text);
    font-family: var(--mono, monospace); font-size: 0.68rem; padding: 2px 5px;
  }
  .col-filter:focus { outline: none; border-color: var(--blue); }
  .col-filter::placeholder { color: var(--text3); opacity: 0.6; }

  /* Fixed row height — virtual scrolling maps scrollTop→row index by ROW_H (28). */
  .frames-scroll tbody tr { cursor: pointer; height: 28px; }
  .frames-scroll tbody td { height: 28px; padding: 0 8px; line-height: 28px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; box-sizing: border-box; }
  .frames-scroll tr.spacer { cursor: default; padding: 0; }
  .frames-scroll tr.spacer td { height: auto; padding: 0; border: none; }
  .frames-scroll td.empty-cell { text-align: center; color: var(--text3); padding: 1.5rem 0; }
  .frames-scroll tbody tr:hover { background: var(--surface2); }
  .frames-scroll tbody tr.sel { background: rgba(59,130,246,0.16); }
  .frames-scroll tbody tr.sel td { color: var(--text); }
  .frames-scroll td.creature { color: var(--text); }
  .frames-scroll td.mono, .frames-scroll th.num, .frames-scroll td.num { font-variant-numeric: tabular-nums; }
  .frames-scroll th.num, .frames-scroll td.num { text-align: right; }
  .frames-scroll td.mods { color: var(--text3); }
  .frames-scroll tr.killrow td.creature::after { content: ' ☠'; color: var(--red); }

  .frames-viewer { position: sticky; top: 1rem; display: flex; flex-direction: column; gap: 0.6rem; }
  .viewer-controls { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .btn-group { display: inline-flex; }
  .btn-group .btn:first-child { border-top-right-radius: 0; border-bottom-right-radius: 0; }
  .btn-group .btn:last-child { border-top-left-radius: 0; border-bottom-left-radius: 0; margin-left: -1px; }
  .jump { display: flex; gap: 0.35rem; margin-left: auto; }
  .jump input {
    width: 90px; background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); font-size: 0.76rem; padding: 0.3rem 0.5rem;
  }
  .frame-img-wrap { background: #000; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
  .frame-img-wrap.actual { overflow: auto; max-height: 78vh; }
  .frame-img { display: block; width: 100%; height: auto; }
  /* 1:1 — render at the frame's native pixel size, scroll inside the wrapper. */
  .frame-img.actual { width: auto; max-width: none; height: auto; }
  .frame-caption {
    display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap;
    font-size: 0.78rem; color: var(--text2);
  }
  .frame-caption .sep { color: var(--text3); }
  .frame-caption .amt { color: var(--text); font-variant-numeric: tabular-nums; font-weight: 600; }
  .frame-caption .src { color: var(--blue); }
  .frame-caption .mono { font-family: var(--mono, monospace); }

  /* ── Lightbox ─────────────────────────────────────────────────────────── */
  .lightbox {
    position: fixed; inset: 0; z-index: 4000; display: flex;
    background: rgba(0, 0, 0, 0.92); overflow: auto;
  }
  .lb-backdrop { position: absolute; inset: 0; border: none; background: transparent;
    padding: 0; cursor: zoom-out; }
  .lb-close {
    position: fixed; top: 1rem; right: 1.25rem; z-index: 2;
    width: 2rem; height: 2rem; border-radius: 6px; cursor: pointer;
    background: rgba(255, 255, 255, 0.1); border: 1px solid var(--border2); color: #fff;
    font-size: 0.95rem; line-height: 1;
  }
  .lb-close:hover { background: rgba(255, 255, 255, 0.2); }
  .lb-imgbtn { position: relative; z-index: 1; margin: auto; padding: 0; border: none;
    background: transparent; cursor: zoom-in; display: flex; }
  .lb-imgbtn.zoomed { cursor: zoom-out; }
  .lb-img { display: block; max-width: 96vw; max-height: 94vh; width: auto; height: auto;
    object-fit: contain; }
  .lb-img.zoom { max-width: none; max-height: none; }
  .lb-nav {
    position: fixed; bottom: 1rem; left: 50%; transform: translateX(-50%); z-index: 2;
    display: flex; align-items: center; gap: 0.6rem; max-width: 92vw;
    background: rgba(0, 0, 0, 0.65); border: 1px solid var(--border2); border-radius: 8px;
    padding: 0.35rem 0.7rem; color: #fff;
    font-family: var(--mono, monospace); font-size: 0.76rem;
  }
  .lb-nav button { background: rgba(255, 255, 255, 0.12); border: none; color: #fff;
    border-radius: 5px; cursor: pointer; font-size: 1.05rem; padding: 0 0.55rem; line-height: 1.7; }
  .lb-nav button:hover { background: rgba(255, 255, 255, 0.24); }
  .lb-cap { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .loot-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 1rem; }
  .loot-card .kills { color: var(--text3); font-weight: 400; font-size: 0.78rem; font-family: var(--mono, monospace); }
  .tbl-scroll { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; font-family: var(--mono, monospace); font-size: 0.72rem; }
  th, td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  td { color: var(--text2); font-variant-numeric: tabular-nums; }
  td.item { color: var(--text); }
</style>
