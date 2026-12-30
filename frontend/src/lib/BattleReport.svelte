<script lang="ts">
  import FrameLightbox from './FrameLightbox.svelte'
  import { onMount, tick } from 'svelte'
  import { api, type BattleReportData, type DamageInstance } from './api'
  import SpellUsageChart from './SpellUsageChart.svelte'
  import CastIntervals from './CastIntervals.svelte'
  import CharmChart from './CharmChart.svelte'
  import CharmPlanner from './CharmPlanner.svelte'
  import DamageSpread from './DamageSpread.svelte'
  import CritRates from './CritRates.svelte'
  import CreatureHealing from './CreatureHealing.svelte'
  import ManaDrain from './ManaDrain.svelte'
  import DamageTaken from './DamageTaken.svelte'
  import KillTimeline from './KillTimeline.svelte'
  import LootSummary from './LootSummary.svelte'

  export let name: string
  export let onClose: () => void

  let meta: BattleReportData | null = null
  let loading = true
  let error = ''

  // ── Tabs: two hunt-level tabs, then one per relevant player ─────────────────
  // SUMMARY is hunt-wide analysis that belongs to nobody in particular; BROWSER
  // is the damage-instance table + frame viewer. Any other value is a player
  // name — one tab per player the backend flagged relevant, see
  // MIN_INSTANCES_PER_MINUTE. (Player names are title-cased on the way in, so
  // they can't collide with these lowercase keys.)
  const SUMMARY = 'summary'
  const BROWSER = 'browser'
  const TAKEN = 'taken'   // the same browser, for the hits creatures land on players
  let activeTab: string = SUMMARY
  $: players = meta?.meta?.players ?? []
  $: tabPlayers = players.filter((p) => p.relevant)
  $: activePlayer = tabPlayers.find((p) => p.name === activeTab) ?? null

  // ── Frame viewer ────────────────────────────────────────────────────────────
  let instances: Row[] = []
  let instLoading = false
  let instErr = ''
  let selFrame: number | null = null
  let filterText = ''
  let jumpVal = ''
  let fitFrame = true   // inline: fit-to-width vs. 1:1 original pixels
  let lightbox = false  // fullscreen frame viewer

  // ── Dataframe-style columns / sort / per-column filters ─────────────────────
  type ColKey = 'frame' | 'game_time' | 'player' | 'creature' | 'source' | 'amount' | 'mods' | 'skip' | 'hits'
  interface Col { key: ColKey; label: string; num: boolean; cls: string; width: string; ph: string }
  const DEALT_COLS: Col[] = [
    // Only the columns whose content is a fixed size get a pixel width; the
    // four text columns are left to share whatever is left, equally. Fixed
    // widths for those overflow a narrow window (the table sits beside the
    // frame viewer, so it gets ~634px at 1500px wide), and letting only three
    // of them share the slack is what left mods at 108px while the others took
    // 170. An equal split adapts to any width and starves nothing.
    { key: 'frame',     label: 'frame',    num: true,  cls: 'mono',     width: '60px',  ph: '>1000' },
    { key: 'game_time', label: 'time',     num: false, cls: 'mono',     width: '76px',  ph: '03:5' },
    { key: 'player',    label: 'player',   num: false, cls: '',         width: '',      ph: 'name' },
    { key: 'creature',  label: 'creature', num: false, cls: 'creature', width: '',      ph: 'name' },
    { key: 'source',    label: 'source',   num: false, cls: '',         width: '',      ph: 'spell' },
    { key: 'amount',    label: 'dmg',      num: true,  cls: 'num mono', width: '62px',  ph: '>500' },
    { key: 'mods',      label: 'mods',     num: false, cls: 'mods',     width: '',      ph: 'crit' },
    // Not a damage modifier but a caveat on the row, so it gets its own column
    // rather than being mixed into mods: the window turned over on this frame,
    // so hits around it may be missing entirely.
    { key: 'skip',      label: 'skip',     num: false, cls: 'skip',     width: '46px',  ph: 'skip' },
  ]
  const col = (key: ColKey) => DEALT_COLS.find((c) => c.key === key)!
  const TAKEN_COLS: Col[] = [col('frame'), col('game_time'), col('creature'), col('player'), col('amount')]
  const HITS_COL: Col = { key: 'hits', label: 'hits', num: true, cls: 'num mono', width: '56px', ph: '>1' }

  type Row = DamageInstance & { hits: number; moment?: number }
  let taken: Row[] = []
  let takenErr = ''
  let together = false   // add up hits on consecutive log lines

  function groupHits(rows: Row[]): Row[] {
    const out: Row[] = []
    for (const r of rows) {
      const last = out[out.length - 1]
      if (last && last.moment === r.moment) { last.amount += r.amount; last.hits += 1 }
      else out.push({ ...r })
    }
    return out
  }

  $: onTaken = activeTab === TAKEN
  $: COLS = !onTaken ? DEALT_COLS : together ? [...TAKEN_COLS, HITS_COL] : TAKEN_COLS
  $: source = !onTaken ? instances : together ? groupHits(taken) : taken
  $: sourceErr = onTaken ? takenErr : instErr

  function setTogether(on: boolean) {
    together = on
    if (on) return
    // The hits column goes away, so nothing may keep filtering or sorting on it.
    const { hits: _, ...rest } = colFilters
    colFilters = rest
    if (sortKey === 'hits') sortKey = null
  }

  // Each browser keeps its own filters, sorting and frame.
  interface View { filterText: string; colFilters: Record<string, string>; sortKey: ColKey | null; sortDir: 1 | -1; selFrame: number | null }
  const views: Record<string, View> = {}
  let shown = BROWSER

  async function openBrowser(tab: string) {
    if (tab !== shown) {
      views[shown] = { filterText, colFilters, sortKey, sortDir, selFrame }
      ;({ filterText, colFilters, sortKey, sortDir, selFrame } = views[tab]
        ?? { filterText: '', colFilters: {}, sortKey: null, sortDir: 1, selFrame: (tab === TAKEN ? taken : instances)[0]?.frame ?? null })
      shown = tab
    }
    activeTab = tab
    await tick()
    scrollTop = 0
    if (scrollEl) scrollEl.scrollTop = 0
    if (selFrame != null) selectAndScroll(selFrame)
  }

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

  const NO_ATTACKER = 'no attacker named'
  const nobody = () => (activeTab === TAKEN ? NO_ATTACKER : '—')

  function cellText(r: Row, key: ColKey): string {
    switch (key) {
      case 'frame':     return String(r.frame)
      case 'game_time': return r.game_time ?? '—'
      case 'player':    return r.player
      case 'creature':  return r.creature ?? nobody()
      case 'source':    return r.source || '—'
      case 'amount':    return n(r.amount)
      case 'mods':      return r.mods + (r.kill ? (r.mods !== '—' ? ', kill' : 'kill') : '')
      case 'skip':      return r.skip ? 'skip' : '—'
      case 'hits':      return n(r.hits)
    }
  }

  function matchCol(r: Row, col: Col, q: string): boolean {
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

  async function loadTaken() {
    try {
      const r = await api.takenInstances(name)
      taken = r.rows.map((h) => ({ ...h, source: '', damage_id: null, kill: false, mods: '—', skip: false, hits: 1 }))
      if (!r.ready) takenErr = r.reason ?? 'No instance data.'
      else if (!taken.length) takenErr = 'No hits on players recorded.'
    } catch (e) {
      takenErr = e instanceof Error ? e.message : String(e)
    }
  }

  async function loadInstances() {
    instLoading = true
    instErr = ''
    try {
      const r = await api.instances(name)
      instances = r.ready ? r.rows.map((h) => ({ ...h, hits: 1 })) : []
      if (!r.ready) instErr = r.reason ?? 'No instance data.'
      if (instances.length) selFrame = instances[0].frame
    } catch (e) {
      instErr = e instanceof Error ? e.message : String(e)
    } finally {
      instLoading = false
    }
  }

  $: hasActiveView = !!(filterText.trim() || sortKey
    || COLS.some((c) => (colFilters[c.key] ?? '').trim()))

  $: filtered = (() => {
    let rows = source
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
    ? source.find((r) => r.frame === selFrame) ?? null
    : null

  $: creatureName = selRow?.creature ?? (onTaken ? NO_ATTACKER : '—')
  $: [hitter, target] = onTaken ? [creatureName, selRow?.player] : [selRow?.player, creatureName]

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
  $: viewSig = `${filterText}|${JSON.stringify(colFilters)}|${sortKey}|${sortDir}|${activeTab}|${together}`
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

  // Step between damage instances (table rows). The selection is keyed by
  // frame, and one frame routinely carries a dozen hits (an AoE spell landing
  // on a whole pack), so stepping a single row forward would re-select the
  // frame already showing and look like a dead button — walk on until the
  // frame actually changes. Backwards never hit this: findIndex lands on the
  // first row of the frame, so the row before it is already a different one.
  function stepFrame(dir: 1 | -1) {
    if (!filtered.length) return
    const idx = filtered.findIndex((r) => r.frame === selFrame)
    if (idx === -1) { selectAndScroll(filtered[0].frame); return }
    for (let i = idx + dir; i >= 0 && i < filtered.length; i += dir) {
      if (filtered[i].frame !== selFrame) { selectAndScroll(filtered[i].frame); return }
    }
  }

  // Step raw video frames (± delta), independent of the table.
  function stepVideoFrame(delta: number) {
    if (selFrame == null) return
    const max = meta?.meta?.fmax ?? selFrame + Math.abs(delta)
    selFrame = Math.max(0, Math.min(selFrame + delta, max))
  }

  function doJump() {
    const f = parseInt(jumpVal, 10)
    if (!Number.isNaN(f)) selFrame = f
  }

  onMount(async () => {
    try {
      meta = await api.report(name)
      if (!meta.ready) error = meta.reason ?? 'Report not available.'
      else await Promise.all([loadInstances(), loadTaken()])
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    } finally {
      loading = false
    }
  })

  // ── Formatting helpers ──────────────────────────────────────────────────────
  const n = (x: number) => x.toLocaleString()

  function fmtDuration(secs: number | null): string {
    if (!secs) return '—'
    const h = Math.floor(secs / 3600), m = Math.floor((secs % 3600) / 60), s = secs % 60
    return h ? `${h}h ${m}m ${s}s` : `${m}m ${s}s`
  }
</script>

{#if lightbox && selFrame != null}
  <FrameLightbox {name} bind:frame={selFrame} max={meta?.meta?.fmax ?? Infinity} item="hit"
                 onItem={stepFrame} onClose={() => (lightbox = false)}>
    {#if selRow} · {hitter} → {target} · {n(selRow.amount)}{selRow.source ? ` · ${selRow.source}` : ''}{/if}
  </FrameLightbox>
{/if}

<div class="report-overlay">
  <header class="rep-head">
    <div class="head-main">
      <p class="eyebrow">tibi-ai · battle analysis</p>
      <h1>{meta?.meta?.title ?? name}</h1>
      {#if meta?.ready}
        <p class="meta">
          {meta.meta.t_start} → {meta.meta.t_end} ({fmtDuration(meta.meta.duration_s)})
        </p>
      {/if}
    </div>
    <div class="head-actions">
      <button class="btn" on:click={onClose}>Close ✕</button>
    </div>
  </header>

  {#if loading}
    <div class="state">Loading report…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else}
    <nav class="tabs" role="tablist">
      <button class="tab" role="tab" aria-selected={activeTab === SUMMARY}
              class:active={activeTab === SUMMARY} on:click={() => (activeTab = SUMMARY)}>
        Summary
      </button>
      <button class="tab" role="tab" aria-selected={activeTab === BROWSER}
              class:active={activeTab === BROWSER} on:click={() => openBrowser(BROWSER)}>
        Damage browser <span class="tab-count">{instances.length.toLocaleString()}</span>
      </button>
      <button class="tab" role="tab" aria-selected={activeTab === TAKEN}
              class:active={activeTab === TAKEN} on:click={() => openBrowser(TAKEN)}
              title="Every hit creatures landed on players">
        Creature damage browser <span class="tab-count">{taken.length.toLocaleString()}</span>
      </button>
      {#each tabPlayers as p (p.name)}
        <button class="tab" role="tab" aria-selected={activeTab === p.name}
                class:active={activeTab === p.name} on:click={() => (activeTab = p.name)}
                title="{n(p.instances)} hits · {p.per_min ?? '—'}/min">
          {p.name} <span class="tab-count">{n(p.instances)}</span>
        </button>
      {/each}
    </nav>

    {#if activeTab === SUMMARY}
      <section class="summary-analysis">
        <KillTimeline {name} />
        <LootSummary {name} />
        <CreatureHealing {name} />
        <ManaDrain {name} />
      </section>
    {:else if activePlayer}
      <section class="player-analysis">
        <SpellUsageChart {name} player={activePlayer.name} />
        <CastIntervals {name} player={activePlayer.name} />
        <DamageSpread {name} player={activePlayer.name} />
        <CritRates {name} player={activePlayer.name} />
        <CharmChart {name} player={activePlayer.name} />
        {#key activePlayer.name}<CharmPlanner {name} player={activePlayer.name} />{/key}
        <DamageTaken {name} player={activePlayer.name} />
      </section>
    {:else}
      <section class="frames-layout">
        <div class="card frames-table-card">
          <div class="frames-table-head">
            <h2>{onTaken ? 'Hits on players' : 'Damage instances'} <span class="fcount">{filtered.length.toLocaleString()}{filtered.length !== source.length ? ` / ${source.length.toLocaleString()}` : ''}</span></h2>
            <div class="head-tools">
              {#if onTaken}
                <div class="modes" role="group" aria-label="Hits on consecutive log lines">
                  <button aria-pressed={!together} class:active={!together} on:click={() => setTogether(false)}
                          title="One row for every hit in the log">Each hit</button>
                  <button aria-pressed={together} class:active={together} on:click={() => setTogether(true)}
                          title="Add up hits by the same kind of creature on the same player when nothing else comes between them in the log">Consecutive together</button>
                </div>
              {/if}
              <input class="frame-filter" type="text" placeholder="search all columns…" bind:value={filterText} />
              {#if hasActiveView}
                <button class="btn ghost small" on:click={clearView}>Clear</button>
              {/if}
            </div>
          </div>
          {#if instLoading}
            <div class="state">Loading instances…</div>
          {:else if sourceErr}
            <div class="state err">{sourceErr}</div>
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
                          class:skipped={r.skip}
                          title={r.skip ? 'The log window overflowed on this frame — hits around it may be missing' : undefined}
                          on:click={() => (selFrame = r.frame)}>
                        {#each COLS as c}
                          <td class={c.cls} title={cellText(r, c.key)}>{cellText(r, c.key)}</td>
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
            <button class="btn" on:click={() => (lightbox = true)}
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
                <span>{hitter} → {target}</span>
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
    gap: 1rem; flex-wrap: wrap; margin-bottom: 1.25rem;
  }
  .eyebrow {
    font-family: var(--mono, ui-monospace, monospace); font-size: 0.68rem;
    letter-spacing: 0.12em; text-transform: uppercase; color: var(--text3); margin: 0 0 0.35rem;
  }
  h1 { font-size: 1.5rem; margin: 0 0 0.3rem; letter-spacing: -0.02em; font-weight: 650; }
  .meta { font-family: var(--mono, ui-monospace, monospace); font-size: 0.8rem; color: var(--text2); margin: 0; }
  .head-actions { display: flex; gap: 0.5rem; }
  .btn {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 6px;
    color: var(--text); cursor: pointer; font-size: 0.8rem; padding: 0.35rem 0.75rem;
  }
  .btn:hover { border-color: var(--text3); }
  .btn.ghost { background: transparent; color: var(--text2); }

  .state { padding: 3rem 0; text-align: center; color: var(--text2); font-family: var(--mono, monospace); }
  .state.err { color: var(--red); }

  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }

  /* ── Player tabs ──────────────────────────────────────────────────────── */
  .tabs {
    display: flex; align-items: flex-end; gap: 0.2rem; flex-wrap: wrap;
    border-bottom: 1px solid var(--border); margin-bottom: 0.9rem;
  }
  .tab {
    background: transparent; border: 1px solid transparent; border-bottom: none;
    border-radius: 8px 8px 0 0; color: var(--text2); cursor: pointer;
    font-size: 0.82rem; padding: 0.4rem 0.85rem; margin-bottom: -1px;
    display: inline-flex; align-items: center; gap: 0.4rem;
  }
  .tab:hover { color: var(--text); background: var(--surface2); }
  .tab.active {
    background: var(--surface); border-color: var(--border);
    color: var(--text); font-weight: 600;
    box-shadow: inset 0 2px 0 var(--gold);
  }
  .tab-count {
    font-family: var(--mono, monospace); font-size: 0.66rem; color: var(--text3);
    background: var(--surface2); border-radius: 999px; padding: 0.05rem 0.4rem;
  }
  .tab.active .tab-count { color: var(--text2); }
  .card h2 { font-size: 0.95rem; margin: 0 0 0.15rem; font-weight: 600; }

  /* ── Per-player analysis ──────────────────────────────────────────────── */
  .player-analysis,
  .summary-analysis { display: flex; flex-direction: column; gap: 1rem; }

  /* ── Frame viewer ─────────────────────────────────────────────────────── */
  .frames-layout {
    display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
    gap: 1rem; align-items: start;
  }

  .frames-table-card { padding: 0.9rem 1rem 1rem; display: flex; flex-direction: column; min-height: 0; }
  .frames-table-head { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; flex-wrap: wrap; margin-bottom: 0.6rem; }
  .frames-table-head h2 { margin: 0; }
  .fcount { color: var(--text3); font-weight: 400; font-size: 0.72rem; font-family: var(--mono, monospace); margin-left: 0.35rem; }
  .head-tools { display: flex; align-items: center; gap: 0.5rem; flex: 1 1 220px; justify-content: flex-end; }
  .btn.small { font-size: 0.72rem; padding: 0.25rem 0.55rem; }
  .modes { display: inline-flex; flex: none; border: 1px solid var(--border2); border-radius: 6px; overflow: hidden; }
  .modes button { padding: 0.3rem 0.6rem; border: none; background: transparent; color: var(--text2); font-size: 0.72rem; white-space: nowrap; cursor: pointer; }
  .modes button + button { border-left: 1px solid var(--border2); }
  .modes button:hover { color: var(--text); }
  .modes button.active { background: var(--surface2); color: var(--text); font-weight: 600; }
  .modes button:focus-visible { outline-offset: -2px; }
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
  .frames-scroll td.skip { color: var(--text3); font-family: var(--mono, monospace); }
  /* The flagged rows are the ones worth spotting while scrolling. */
  .frames-scroll tr.skipped td.skip { color: var(--amber, #f59e0b); font-weight: 600; }
  .frames-scroll tr.skipped td.mono:first-child { box-shadow: inset 2px 0 0 var(--amber, #f59e0b); }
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

  table { border-collapse: collapse; width: 100%; font-family: var(--mono, monospace); font-size: 0.72rem; }
  th, td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
  th { color: var(--text3); text-transform: uppercase; letter-spacing: 0.05em; font-size: 0.62rem; font-weight: 600; }
  td { color: var(--text2); font-variant-numeric: tabular-nums; }

  /* Too narrow for both side by side: table on top, short enough that the
     frame below it stays in view. */
  @media (max-width: 1200px) {
    .frames-layout { grid-template-columns: minmax(0, 1fr); }
    .frames-scroll { height: 36vh; min-height: 200px; }
    .frames-viewer { position: static; }
  }
</style>
