<script lang="ts">
  import { api, type LootSummaryData } from './api'

  export let name: string

  let data: LootSummaryData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''
  /** Creature name → collapsed. Everything starts open. */
  let collapsed: Record<string, boolean> = {}

  /** Which cell is being priced (creature + item), and the text in its input.
   *  The price itself is per item, but only the row that was clicked turns
   *  into a field. */
  let editing: string | null = null
  let draft = ''
  let saving = false
  let saveErr = ''

  async function load(video: string, silent = false) {
    if (!silent) loading = true
    error = ''
    try {
      const r = await api.lootSummary(video)
      data = r
      if (!r.ready) error = r.reason ?? 'No loot data.'
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    } finally {
      loading = false
    }
  }

  const cellKey = (creature: string, item: string) => `${creature}\u0000${item}`

  function startEdit(creature: string, item: string, current: number | null) {
    editing = cellKey(creature, item)
    draft = current == null ? '' : String(current)
    saveErr = ''
  }

  /** Save the typed price. Blank clears the override and the wiki's value
   *  comes back. Prices are per item, not per hunt, so the whole summary is
   *  refetched: the same drop under another creature, and every gp/kill
   *  header, moves with it. */
  async function commitEdit(creature: string, item: string) {
    if (editing !== cellKey(creature, item)) return
    const text = draft.trim()
    const value = text === '' ? null : Math.round(Number(text))
    if (value !== null && (!Number.isFinite(value) || value < 0)) {
      saveErr = `"${text}" is not a gold amount`
      return
    }
    editing = null
    saving = true
    saveErr = ''
    try {
      await api.setItemValue(item, value)
      await load(name, true)
    } catch (e) {
      saveErr = e instanceof Error ? e.message : String(e)
    } finally {
      saving = false
    }
  }

  function onKey(e: KeyboardEvent, creature: string, item: string) {
    if (e.key === 'Enter') commitEdit(creature, item)
    else if (e.key === 'Escape') { editing = null; saveErr = '' }
  }

  /** The input replaces a cell mid-table; focus has to follow it there. */
  function focusInput(node: HTMLInputElement) {
    node.focus()
    node.select()
  }

  $: if (name !== loadedKey) {
    loadedKey = name
    collapsed = {}
    editing = null
    saveErr = ''
    load(name)
  }

  $: rows = data?.rows ?? []
  $: totalKills = data?.kills ?? 0

  // Coin stacks run to the hundreds while a mushroom is 1.5 — a shared column
  // width keeps them aligned, so precision scales with magnitude instead.
  const num = (v: number) =>
    v >= 100 ? Math.round(v).toLocaleString()
             : v >= 10 ? v.toFixed(1) : v.toFixed(2)
  const pct = (v: number) => (v * 100 >= 99.95 ? '100' : (v * 100).toFixed(1)) + '%'
  // Loot value runs from a few gold to millions; a k/m suffix keeps the header
  // one glance wide.
  const gold = (v: number) =>
    v >= 1e6 ? (v / 1e6).toFixed(2) + 'm'
             : v >= 1e3 ? (v / 1e3).toFixed(1) + 'k'
                        : Math.round(v).toLocaleString()
</script>

<div class="card loot-card">
  <div class="loot-head">
    <h2>Loot</h2>
    {#if !loading && !error && rows.length}
      <span class="sub">{totalKills.toLocaleString()} kills · {rows.length} creature{rows.length === 1 ? '' : 's'}</span>
    {/if}
  </div>

  {#if loading}
    <div class="state">Loading loot…</div>
  {:else if error}
    <div class="state err">{error}</div>
  {:else if !rows.length}
    <div class="state">No loot recorded for this hunt.</div>
  {:else}
    {#if saveErr}<div class="save-err">{saveErr}</div>{/if}
    <div class="creatures">
      {#each rows as c (c.creature)}
        <section class="creature">
          <button
            class="creature-head"
            aria-expanded={!collapsed[c.creature]}
            on:click={() => (collapsed = { ...collapsed, [c.creature]: !collapsed[c.creature] })}
          >
            <span class="chev" class:closed={collapsed[c.creature]}>▾</span>
            <h3>{c.creature}</h3>
            <span class="kills">{c.kills.toLocaleString()} kills</span>
            <span
              class="value"
              title="{Math.round(c.value_per_kill).toLocaleString()} gold per kill at NPC prices ({c.value_total.toLocaleString()} total){c.unpriced ? ` — ${c.unpriced} item${c.unpriced === 1 ? '' : 's'} have no recorded value and count as zero` : ''}"
            >{gold(c.value_per_kill)} gp/kill{#if c.unpriced}<span class="warn">*</span>{/if}</span>
            <span class="items-n">{c.items.length} item{c.items.length === 1 ? '' : 's'}</span>
          </button>

          {#if !collapsed[c.creature]}
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th class="item-col">Item</th>
                    <th class="num">Drops</th>
                    <th class="num">Rate</th>
                    <th class="num">Avg/drop</th>
                    <th class="num">Avg/kill</th>
                    <th class="num">Min</th>
                    <th class="num">Max</th>
                    <th class="num">Total</th>
                    <th class="num" title="What an NPC pays per unit — click to edit">Unit gp</th>
                  </tr>
                </thead>
                <tbody>
                  {#each c.items as it (it.item)}
                    <tr class:coin={it.is_coin}>
                      <td class="item-col">{it.item}</td>
                      <td class="num dim">{it.drops.toLocaleString()}</td>
                      <td class="num">
                        <span class="rate-cell">
                          <span class="rate-bar" style="width:{it.drop_rate * 100}%"></span>
                          <span class="rate-text">{pct(it.drop_rate)}</span>
                        </span>
                      </td>
                      <td class="num strong">{num(it.avg_per_drop)}</td>
                      <td class="num">{num(it.avg_per_kill)}</td>
                      <td class="num dim">{it.min ?? '—'}</td>
                      <td class="num dim">{it.max ?? '—'}</td>
                      <td class="num dim">{it.total.toLocaleString()}</td>
                      <td class="num unit">
                        {#if editing === cellKey(c.creature, it.item)}
                          <input
                            class="unit-input"
                            type="text" inputmode="numeric"
                            placeholder="—"
                            bind:value={draft}
                            use:focusInput
                            on:keydown={(e) => onKey(e, c.creature, it.item)}
                            on:blur={() => commitEdit(c.creature, it.item)}
                          />
                        {:else}
                          <button
                            class="unit-btn"
                            class:custom={it.custom_value}
                            class:unset={it.npcvalue == null}
                            disabled={saving}
                            title={it.custom_value
                              ? 'Your price, not the wiki’s — click to change, clear to restore'
                              : 'Click to set a price'}
                            on:click={() => startEdit(c.creature, it.item, it.npcvalue)}
                          >{it.npcvalue == null ? '—' : it.npcvalue.toLocaleString()}</button>
                        {/if}
                      </td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
          {/if}
        </section>
      {/each}
    </div>
  {/if}
</div>

<style>
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 1rem 1.1rem 1.15rem;
  }
  .loot-card { max-width: 900px; }
  .loot-head {
    display: flex; align-items: baseline; justify-content: space-between;
    gap: 1rem; flex-wrap: wrap; margin-bottom: 0.85rem;
  }
  h2 { font-size: 0.95rem; margin: 0; font-weight: 600; }
  .sub {
    font-family: var(--mono, monospace); font-size: 0.7rem; color: var(--text3);
    font-variant-numeric: tabular-nums;
  }
  .state {
    padding: 2rem 0; text-align: center; color: var(--text2);
    font-family: var(--mono, monospace); font-size: 0.8rem;
  }
  .state.err { color: var(--red); }

  .creatures { display: flex; flex-direction: column; gap: 0.5rem; }
  .creature { border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }

  .creature-head {
    display: flex; align-items: baseline; gap: 0.6rem; width: 100%;
    background: var(--surface2); border: none; border-radius: 0;
    padding: 0.5rem 0.7rem; cursor: pointer; text-align: left;
    font: inherit; color: inherit;
  }
  .creature-head:hover { background: var(--border); }
  .chev {
    color: var(--text3); font-size: 0.7rem; line-height: 1;
    transition: transform 120ms ease-out;
  }
  .chev.closed { transform: rotate(-90deg); }
  h3 { font-size: 0.82rem; margin: 0; font-weight: 600; color: var(--text); }
  .kills, .items-n, .value {
    font-family: var(--mono, monospace); font-size: 0.68rem; color: var(--text3);
    font-variant-numeric: tabular-nums;
  }
  .value { color: var(--text2); }
  /* Marks a total that under-counts: some drops have no price on the wiki. */
  .warn { color: var(--text3); }
  .items-n { margin-left: auto; }

  /* Nine numeric columns do not fit every viewport; scroll the table, never
     the page. */
  .table-wrap { overflow-x: auto; }
  table { border-collapse: collapse; width: 100%; font-size: 0.76rem; min-width: 640px; }
  th {
    padding: 0.4rem 0.6rem; text-align: left; font-size: 0.62rem; font-weight: 600;
    text-transform: uppercase; letter-spacing: 0.06em; color: var(--text3);
    white-space: nowrap; border-bottom: 1px solid var(--border);
  }
  td {
    padding: 0.34rem 0.6rem; color: var(--text2); white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }
  tbody tr { border-bottom: 1px solid var(--border); }
  tbody tr:last-child { border-bottom: none; }
  tbody tr:hover { background: var(--surface2); }
  tbody tr.coin td.item-col { color: var(--text); font-weight: 500; }

  .item-col {
    text-align: left; white-space: normal; min-width: 11rem;
    font-family: inherit;
  }
  .num { text-align: right; font-family: var(--mono, monospace); }
  td.strong { color: var(--text); font-weight: 600; }
  td.dim { color: var(--text3); }

  /* The rate reads as a bar behind the number: scanning a loot table is mostly
     "how often", and a column of bare percentages makes that hard to see. The
     fill runs from the left inside a fixed track and stays translucent, so the
     number on top is legible at 100% as well as at 1%. */
  .rate-cell {
    position: relative; display: inline-flex; align-items: center;
    justify-content: flex-end; width: 4.2rem; height: 15px;
    padding: 0 0.32rem; border-radius: 3px; overflow: hidden;
    background: var(--surface2);
  }
  .rate-bar {
    position: absolute; left: 0; top: 0; bottom: 0;
    background: rgba(96, 165, 250, 0.32);
  }
  .rate-text { position: relative; }

  /* The unit price is the one editable number here, so it reads as a field:
     a bare number until hover, an input once clicked. */
  .unit { padding: 0.2rem 0.35rem; }
  .unit-btn, .unit-input {
    width: 4.6rem; height: 20px; padding: 0 0.35rem; border-radius: 3px;
    font: inherit; font-family: var(--mono, monospace); font-size: 0.76rem;
    font-variant-numeric: tabular-nums; text-align: right;
  }
  .unit-btn {
    background: none; border: 1px solid transparent; color: var(--text2);
    cursor: pointer;
  }
  .unit-btn:hover:not(:disabled) { border-color: var(--border); background: var(--surface2); }
  .unit-btn:disabled { cursor: default; opacity: 0.5; }
  .unit-btn.unset { color: var(--text3); }
  /* A price the wiki did not supply: keep it visibly the user's own. */
  .unit-btn.custom { color: var(--text); font-weight: 600; }
  .unit-input {
    background: var(--surface2); border: 1px solid var(--blue);
    color: var(--text); outline: none;
  }

  .save-err {
    margin-bottom: 0.5rem; color: var(--red);
    font-family: var(--mono, monospace); font-size: 0.7rem;
  }
</style>
