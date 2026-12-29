<script lang="ts">
  import { onMount } from 'svelte'
  import { api, type WeaponEntry, type ProficiencyDetection } from './api'

  export let name: string = ''

  const BG_URL     = 'https://static.wikia.nocookie.net/tibia/images/8/81/Npcs_Window_Back.png/revision/latest?cb=20100301155929&path-prefix=en'
  const BORDER_URL = 'https://static.wikia.nocookie.net/tibia/images/2/25/Weapon_Proficiency_Border_Active.png/revision/latest?cb=20250625211543&path-prefix=en'

  let weapons: WeaponEntry[] = []
  let query    = ''
  let selected: WeaponEntry | null = null
  let open     = false
  let loading  = true
  let locked   = false

  // Weapon Proficiency window auto-detected from the video (extract_proficiency.py)
  let detection: ProficiencyDetection | null = null
  let autoApplied = false   // true when we pre-filled an empty build from detection
  let detecting = false     // true while the extract_proficiency task is running
  let detectError = ''

  // tierIdx → perkIdx within that tier; at most one selection per column
  let selection: Record<number, number> = {}

  $: filtered = query.trim()
    ? weapons.filter(w => w.name.toLowerCase().includes(query.toLowerCase()))
    : weapons

  // The detection is "applied" once the weapon and perks match what was detected.
  $: applied = !!(detection?.detected && selected && selected.name === detection.weapon
    && perkEntries(selected, selection).join('|') === (detection.perks ?? []).join('|'))

  $: hasSwapped = !!selected?.proficiency.some(t => t.some(p => p.swapped))

  /** The chosen perks as the build stores them: "T{tierIdx}:{perkText}", which
   *  survives the same text appearing in different tiers. */
  function perkEntries(w: WeaponEntry, sel: Record<number, number>): string[] {
    return Object.entries(sel)
      .sort((a, b) => +a[0] - +b[0])
      .map(([t, p]) => {
        const text = w.proficiency[+t]?.[p]?.text
        return text ? `T${t}:${text}` : ''
      })
      .filter(Boolean)
  }

  /** The weapon with those perks selected. The game lets a perk be swapped for
   *  one the weapon doesn't list, so an unlisted one is added to its tier. */
  function withPerks(w: WeaponEntry, entries: string[], allowSwapped = true) {
    const tiers = w.proficiency.map(t => [...t])
    const sel: Record<number, number> = {}
    for (const entry of entries) {
      const m = entry.match(/^T(\d+):(.+)$/)
      if (m) {
        const tier = tiers[+m[1]]
        if (!tier) continue
        let idx = tier.findIndex(p => p.text === m[2])
        if (idx < 0 && allowSwapped) {
          idx = tier.push({ text: m[2], img: '', small_img: '', title: 'Swapped perk', swapped: true }) - 1
        }
        if (idx >= 0) sel[+m[1]] = idx
      } else {
        // Legacy plain text: match first occurrence across all tiers
        const t = tiers.findIndex((tier, i) => !(i in sel) && tier.some(p => p.text === entry))
        if (t >= 0) sel[t] = tiers[t].findIndex(p => p.text === entry)
      }
    }
    return { weapon: { ...w, proficiency: tiers }, sel }
  }

  onMount(async () => {
    try {
      weapons = await api.weapons()
      if (name) {
        await restoreFromBuild()
        try { detection = await api.proficiency(name) } catch { detection = null }
        // Pre-fill an untouched build straight from the detection.
        if (detection?.detected && detection.weapon && !selected) {
          await applyDetection()
          autoApplied = true
        }
      }
    } catch (e) {
      console.error('Failed to load weapons', e)
    } finally {
      loading = false
    }
  })

  // Run extract_proficiency.py on the video, poll until it finishes, then
  // reload the detection. Auto-fills an untouched build the same way onMount does.
  async function detectFromVideo() {
    if (!name || detecting) return
    detecting = true
    detectError = ''
    try {
      const { task_id } = await api.runStep(name, 'proficiency')
      let status = 'running'
      while (status === 'running') {
        await new Promise(r => setTimeout(r, 1000))
        status = (await api.task(task_id)).status
      }
      try { detection = await api.proficiency(name) } catch { detection = null }
      if (status !== 'done') {
        detectError = 'Detection task failed — check the task log.'
      } else if (!detection?.detected) {
        detectError = 'No Weapon Proficiency window found in the first 60s.'
      } else if (detection.weapon && !selected) {
        await applyDetection()
        autoApplied = true
      }
    } catch (e) {
      console.error('Proficiency detection failed', e)
      detectError = e instanceof Error ? e.message : String(e)
    } finally {
      detecting = false
    }
  }

  // Fill weapon + perks from the video detection and persist to the build.
  async function applyDetection() {
    if (!detection?.detected || !detection.weapon) return
    const w = weapons.find(x => x.name === detection!.weapon)
    if (!w) return
    const { weapon, sel } = withPerks(w, detection.perks ?? [])
    selected  = weapon
    selection = sel
    query     = w.name
    open      = false
    if (name) {
      try {
        const build = await api.build(name)
        await api.putBuild(name, { ...build, weapon: w.name, perks: detection.perks ?? [] })
      } catch (e) {
        console.error('Failed to apply detected proficiency', e)
      }
    }
  }

  async function restoreFromBuild() {
    try {
      const build = await api.build(name)
      locked = build.proficiency_locked ?? false
      if (!build.weapon) return
      const w = weapons.find(x => x.name === build.weapon)
      if (!w) return
      const { weapon, sel } = withPerks(w, build.perks ?? [])
      selected  = weapon
      selection = sel
      query     = w.name
    } catch (_) {
      // no build.json yet — fine
    }
  }

  async function pick(w: WeaponEntry) {
    selected = w
    query    = w.name
    open     = false
    selection = {}
    if (!name) return
    try {
      const build = await api.build(name)
      // Perks swapped in on another weapon don't follow to this one.
      const { weapon, sel } = withPerks(w, build.perks ?? [], build.weapon === w.name)
      selected  = weapon
      selection = sel
      await api.putBuild(name, { ...build, weapon: w.name, perks: perkEntries(weapon, sel) })
    } catch (e) {
      console.error('Failed to save weapon', e)
    }
  }

  function saveWeapon(weaponName: string) {
    if (!name) return
    api.build(name).then(build =>
      api.putBuild(name, { ...build, weapon: weaponName })
    ).catch(e => console.error('Failed to save weapon', e))
  }

  function saveLocked(value: boolean) {
    if (!name) return
    api.build(name).then(build =>
      api.putBuild(name, { ...build, proficiency_locked: value })
    ).catch(e => console.error('Failed to save locked state', e))
  }

  function clear() {
    if (locked) return
    selected = null; query = ''; open = false; selection = {}
    if (name) saveWeapon('')
  }
  function onInput() { open = true; if (selected && query !== selected.name) selected = null }

  function togglePerk(tierIdx: number, perkIdx: number) {
    if (locked || !selected) return
    const next = { ...selection }
    if (next[tierIdx] === perkIdx) {
      delete next[tierIdx]
    } else {
      next[tierIdx] = perkIdx
    }
    selection = next
    savePerks()
  }

  async function savePerks() {
    if (!name || !selected) return
    const perks = perkEntries(selected, selection)
    try {
      const build = await api.build(name)
      await api.putBuild(name, { ...build, perks })
    } catch (e) {
      console.error('Failed to save perks', e)
    }
  }
</script>

<div class="wp-root">
  <!-- Auto-detected proficiency from the video -->
  {#if detection?.detected && detection.weapon}
    <div class="wp-detected" class:is-applied={applied}>
      <span class="wp-detected-icon">🎯</span>
      <span class="wp-detected-text">
        Detected in video: <b>{detection.weapon}</b>{#if detection.perks?.length} · {detection.perks.length} perk{detection.perks.length === 1 ? '' : 's'}{/if}
      </span>
      {#if applied}
        <span class="wp-detected-ok">{autoApplied ? '✓ auto-filled' : '✓ applied'}</span>
      {:else}
        <button class="wp-detected-apply" on:click={applyDetection} disabled={locked}>Apply</button>
      {/if}
    </div>
  {/if}
  {#if detectError}
    <div class="wp-detect-error">{detectError}</div>
  {/if}

  <!-- Search + lock bar -->
  <div class="wp-header">
    <span class="wp-title">Weapon Proficiency</span>
    <div class="wp-search-wrap">
      <input
        class="wp-search"
        type="text"
        placeholder={loading ? 'Loading…' : 'Search weapon…'}
        bind:value={query}
        on:input={onInput}
        on:focus={() => { open = true }}
        on:blur={() => setTimeout(() => { open = false }, 150)}
        disabled={loading || locked}
      />
      {#if selected && !locked}
        <button class="wp-clear" on:click={clear} title="Clear">✕</button>
      {/if}
      {#if open && filtered.length > 0}
        <ul class="wp-dropdown">
          {#each filtered.slice(0, 50) as w}
            <li><button class="wp-option" on:click={() => pick(w)}>{w.name}</button></li>
          {/each}
          {#if filtered.length > 50}
            <li class="wp-more">{filtered.length - 50} more — type to narrow</li>
          {/if}
        </ul>
      {/if}
    </div>
    {#if selected}
      <button
        class="wp-lock-btn"
        class:is-locked={locked}
        on:click={() => { locked = !locked; saveLocked(locked) }}
        title={locked ? 'Click to unlock and allow changes' : 'Click to lock and prevent misclicks'}
      >
        {locked ? 'Locked' : 'Lock'}
      </button>
    {/if}
    {#if name}
      <button
        class="wp-detect-btn"
        on:click={detectFromVideo}
        disabled={detecting}
        title="Scan the first 60s of the video for the Weapon Proficiency window"
      >
        {detecting ? 'Detecting…' : detection?.detected ? '↻ Re-detect' : '🎯 Detect'}
      </button>
    {/if}
  </div>

  {#if selected}
  <!--
    Layout mirrors tibia.fandom.com/wiki/Crypt_Splitter exactly.
    CSS class names and rules are taken from MediaWiki:Common.css on the wiki.
  -->
  <div class="prof bevel" style="background-image: url('{BG_URL}')">
    <!-- Tier numbers row (1–7) -->
    <table class="prof-num-table">
      <tbody><tr>
        {#each selected.proficiency as _, i}
          <td><div class="prof-num-cell bevel">{i + 1}</div></td>
        {/each}
      </tr></tbody>
    </table>
    <!-- Perk columns -->
    <table class="prof-table">
      <tbody><tr>
        {#each selected.proficiency as tier, tierIdx}
          <td>
            <div class="prof-block bevel" class:has-swapped={hasSwapped}>
              {#each tier as perk, perkIdx}
                <div
                  class="prof-perk-row"
                  class:is-selected={selection[tierIdx] === perkIdx}
                  class:is-locked={locked}
                  class:is-swapped={perk.swapped}
                  on:click={() => togglePerk(tierIdx, perkIdx)}
                  role="button"
                  tabindex={locked ? -1 : 0}
                  on:keydown={e => { if (!locked && (e.key === 'Enter' || e.key === ' ')) togglePerk(tierIdx, perkIdx) }}
                >
                  {#if perk.swapped}
                    <!-- Known only from its text in the video, so there is no icon. -->
                    <div class="prof-swapped">Swapped</div>
                  {:else}
                  <div class="prof-icon" title={perk.title}>
                    <!--
                      Three child divs match the wiki's nth-child CSS:
                        1st: small perk-type badge (Skillwheel sprite) — top-right
                        2nd: gold border frame
                        3rd: main ability icon (.img32 offset 3px; .img38 fills frame)
                    -->
                    <div>{#if perk.small_img}<img src={perk.small_img} alt="" aria-hidden="true" />{/if}</div>
                    <div><img src={BORDER_URL} alt="" aria-hidden="true" /></div>
                    <div class={perk.img.includes('width/38') ? 'img38' : 'img32'}>
                      {#if perk.img}<img src={perk.img} alt={perk.title} />{/if}
                    </div>
                  </div>
                  {/if}
                  <div class="prof-text bevel">{perk.text}</div>
                </div>
              {/each}
            </div>
          </td>
        {/each}
      </tr></tbody>
    </table>
  </div>
  {:else if !loading}
    <p class="wp-hint">Search for a weapon to see its proficiency table.</p>
  {/if}
</div>

<style>
  /* ── Detection banner ───────────────────────────────────────────────────── */
  .wp-detected {
    display: flex; align-items: center; gap: 0.5rem;
    background: color-mix(in srgb, var(--blue) 12%, transparent);
    border: 1px solid color-mix(in srgb, var(--blue) 45%, transparent);
    border-radius: 6px; padding: 0.4rem 0.6rem; font-size: 0.8rem; color: var(--text2);
  }
  .wp-detected.is-applied {
    background: color-mix(in srgb, var(--green) 12%, transparent);
    border-color: color-mix(in srgb, var(--green) 45%, transparent);
  }
  .wp-detected-icon { flex-shrink: 0; }
  .wp-detected-text { flex: 1; min-width: 0; }
  .wp-detected-text b { color: var(--text); }
  .wp-detected-ok { font-size: 0.76rem; font-weight: 600; color: var(--green); white-space: nowrap; }
  .wp-detected-apply {
    background: var(--blue); color: #fff; border: none; border-radius: 4px;
    font-size: 0.76rem; font-weight: 600; padding: 0.22rem 0.7rem; cursor: pointer;
    white-space: nowrap; transition: opacity 0.15s;
  }
  .wp-detected-apply:hover:not(:disabled) { opacity: 0.88; }
  .wp-detected-apply:disabled { opacity: 0.5; cursor: default; }

  /* Detect / Re-detect button — pushed to the right edge of the header */
  .wp-detect-btn {
    margin-left: auto;
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px;
    color: var(--text); font-size: 0.78rem; font-weight: 600;
    padding: 0.22rem 0.65rem; cursor: pointer; white-space: nowrap;
    transition: border-color 0.15s, background 0.15s;
  }
  .wp-detect-btn:hover:not(:disabled) { border-color: var(--blue); }
  .wp-detect-btn:disabled { opacity: 0.6; cursor: default; }

  .wp-detect-error {
    font-size: 0.76rem; color: var(--red, #e05555);
    background: color-mix(in srgb, var(--red, #e05555) 10%, transparent);
    border: 1px solid color-mix(in srgb, var(--red, #e05555) 40%, transparent);
    border-radius: 5px; padding: 0.3rem 0.55rem;
  }

  /* ── Search + lock bar ──────────────────────────────────────────────────── */
  .wp-root   { display: flex; flex-direction: column; gap: 0.75rem; }
  .wp-header { display: flex; align-items: center; gap: 0.75rem; flex-wrap: wrap; }
  .wp-title  { font-size: 0.82rem; font-weight: 600; color: var(--text2); white-space: nowrap; }

  .wp-search-wrap { position: relative; }
  .wp-search {
    background: var(--surface2); border: 1px solid var(--border2); border-radius: 5px;
    color: var(--text); font-size: 0.82rem; padding: 0.25rem 1.8rem 0.25rem 0.55rem;
    width: 16rem; transition: border-color 0.15s;
  }
  .wp-search:focus    { outline: 2px solid var(--blue); outline-offset: -1px; }
  .wp-search:disabled { opacity: 0.5; }

  .wp-clear {
    position: absolute; right: 0.35rem; top: 50%; transform: translateY(-50%);
    background: none; border: none; color: var(--text3); cursor: pointer;
    font-size: 0.72rem; line-height: 1; padding: 0.15rem;
  }
  .wp-clear:hover { color: var(--text); }

  .wp-dropdown {
    position: absolute; top: calc(100% + 3px); left: 0; z-index: 100;
    background: var(--surface); border: 1px solid var(--border2); border-radius: 6px;
    list-style: none; margin: 0; padding: 0.25rem 0;
    max-height: 220px; overflow-y: auto; width: 100%; min-width: 16rem;
    box-shadow: 0 4px 12px rgba(0,0,0,0.3);
  }
  .wp-option {
    display: block; width: 100%; background: none; border: none; text-align: left;
    color: var(--text); font-size: 0.82rem; padding: 0.3rem 0.65rem; cursor: pointer;
  }
  .wp-option:hover { background: var(--surface2); }
  .wp-more { font-size: 0.72rem; color: var(--text3); padding: 0.25rem 0.65rem; font-style: italic; }

  .wp-hint { font-size: 0.78rem; color: var(--text3); font-style: italic; margin: 0; }

  /* Lock / unlock toggle */
  .wp-lock-btn {
    font-size: 0.78rem; font-weight: 600;
    padding: 0.22rem 0.65rem; border-radius: 4px;
    border: 1px solid var(--border2);
    background: var(--surface2); color: var(--text2);
    cursor: pointer; transition: border-color 0.15s, color 0.15s, background 0.15s;
  }
  .wp-lock-btn:hover            { border-color: var(--text3); color: var(--text); }
  .wp-lock-btn.is-locked        { background: #2a1e06; border-color: #b07010; color: #d4920a; }
  .wp-lock-btn.is-locked:hover  { border-color: #e0a820; color: #f0c030; }

  /* ── Proficiency table — from MediaWiki:Common.css on tibia.fandom.com ───── */

  /* Classic Win95 "sunken" bevel: dark top/left, gray bottom/right */
  .bevel {
    border-top:    1px solid black;
    border-left:   1px solid black;
    border-right:  1px solid gray;
    border-bottom: 1px solid gray;
  }

  /* Outer wrapper: tiled background texture + padding */
  .prof {
    background-repeat: repeat;
    width: fit-content;
    padding: 10px;
    font-family: Verdana, Tahoma, sans-serif;
    font-size: 10px;
    font-weight: bold;
    color: #c0c0c0;
    display: inline-block;
    overflow-x: auto;
    max-width: 100%;
  }

  /* Tier-number row */
  .prof-num-table {
    width: 100%;
    padding-bottom: 10px;
    text-align: center;
    border-collapse: collapse;
  }
  .prof-num-cell {
    width: 106px;
    background-color: #64646491;
    text-align: center;
    padding: 2px 0;
  }

  /* Perk columns table */
  .prof-table { text-align: center; border-collapse: collapse; }

  /* One 106×350px column per tier */
  .prof-block {
    width: 106px;
    height: 350px;
    background-color: #64646491;
    display: grid;
    place-items: center;
    align-content: center;
  }

  /* Each perk row is 105px tall — clickable */
  .prof-perk-row {
    height: 105px;
    width: 100%;
    cursor: pointer;
    display: grid;
    place-items: center;
    transition: background 0.1s;
    outline: none;
  }
  .prof-perk-row:not(.is-locked):hover {
    background: rgba(255, 255, 255, 0.07);
  }
  .prof-perk-row.is-selected {
    background: rgba(255, 200, 40, 0.18);
    box-shadow: inset 0 0 0 1px rgba(255, 200, 40, 0.55);
  }
  .prof-perk-row.is-selected:not(.is-locked):hover {
    background: rgba(255, 200, 40, 0.28);
  }
  .prof-perk-row.is-locked {
    cursor: default;
  }

  /* A perk that isn't on the weapon's list: a label in place of the icon. Every
     column grows, so they stay the same height. */
  .prof-block.has-swapped { height: 425px; }
  .prof-perk-row.is-swapped { height: 75px; }
  .prof-swapped { font-size: 9px; color: #ffc828; }

  /* 38×38 icon container — three child divs stack via nth-child rules below */
  .prof-icon {
    position: relative;
    display: inline-block;
    white-space: nowrap;
    width: 38px;
    height: 38px;
    margin-top: 8px;
    margin-bottom: -2px;
  }
  /* 1st child: small perk-type badge — positioned top-right (overflows box) */
  .prof-icon > div:nth-child(1) {
    position: absolute;
    bottom: 27px;
    left: 27px;
    z-index: 2;
  }
  /* 2nd child: gold border frame */
  .prof-icon > div:nth-child(2) {
    position: absolute;
    bottom: 0;
    right: 0;
    z-index: 1;
  }
  /* 3rd child: main icon div (.img32 or .img38) */
  .prof-icon > div:nth-child(3) {
    position: absolute;
    z-index: 0;
    bottom: 0;
    right: 0;
  }
  /* 32×32 icon: offset 3px inward so it sits centered inside the 38px frame */
  .prof-icon .img32 img {
    position: absolute;
    z-index: 0;
    bottom: 3px;
    right: 3px;
  }

  /* Perk description text */
  .prof-text {
    background-color: #363636;
    width: 102px;
    max-height: 75px;
    min-height: 35px;
    text-align: left;
    font-family: Verdana, Tahoma, sans-serif;
    font-size: 9px;
    font-weight: bold;
    color: #c0c0c0;
    box-sizing: border-box;
    padding: 2px 3px;
  }
</style>
