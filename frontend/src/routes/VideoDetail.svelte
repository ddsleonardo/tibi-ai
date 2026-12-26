<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type VideoRecord, type TaskSnapshot, type WebUiInputNeeded, type OcrSampleFrame, type GlyphMatchItem, type GameWindows } from '../lib/api'
  import BuildPanel from '../lib/BuildPanel.svelte'
  import WeaponProficiency from '../lib/WeaponProficiency.svelte'
  import StatusBadge from '../lib/StatusBadge.svelte'
  import GlyphReviewer from '../lib/GlyphReviewer.svelte'
  import GlyphFilter from '../lib/GlyphFilter.svelte'
  import BattleReport from '../lib/BattleReport.svelte'

  export let name: string
  export let onBack: () => void

  let video: VideoRecord | null = null
  let steps: string[] = []
  let tasks: Record<string, TaskSnapshot> = {}
  let activeLog: string | null = null   // step with log panel open
  let error = ''
  let timer: ReturnType<typeof setInterval>

  // Collapsible column state
  let colStepsOpen = true
  let colFrameOpen = true
  let colBuildOpen  = true

  // Battle report overlay
  let showReport = false

  // Calibration
  let calOpening = false
  // Extra seconds to keep scanning past the default window for an empty
  // background frame (0 = disabled, use the default window only).
  let calBgExtend = 0

  // Calibration result viewer
  let showCalibrationResult = false
  let calibrationData: Record<string, unknown> | null = null
  let gameWindows: GameWindows = { windows: [], warnings: [] }

  // Glyph reviewer
  let showGlyphReviewer = false
  let glyphCandidates: { phrase: string; image_url: string }[] = []

  // OCR sample
  let showOcrSample = false
  let ocrSampleFrames: OcrSampleFrame[] = []

  // Glyph filter (per-video blacklist)
  let showGlyphFilter = false
  let glyphMatches: GlyphMatchItem[] = []
  let glyphBlacklisted: string[] = []
  let glyphFilterLoaded = false

  // Modifiers panel (damage_summary)
  let showModifiers = false
  let modifiersSaving = false
  let modifiersSaved = false
  let modifiersPanel = { weapon_element: '', crit_damage: '', crit_chance: '', bounty: '', prey: '' }

  async function loadGlyphCandidates() {
    try {
      glyphCandidates = await api.wordGlyphsCandidates(name)
      if (glyphCandidates.length > 0) showGlyphReviewer = true
    } catch {}
  }

  async function commitGlyphs(approved: string[]) {
    try {
      await api.wordGlyphsConfirm(name, approved)
      showGlyphReviewer = false
      await load()
    } catch (e: unknown) { error = String(e) }
  }

  async function loadOcrSample() {
    try {
      ocrSampleFrames = await api.ocrSample(name)
      if (ocrSampleFrames.length > 0) showOcrSample = true
    } catch {}
  }

  async function loadGlyphFilter() {
    try {
      const r = await api.ocrGlyphMatches(name)
      glyphMatches = r.matched
      glyphBlacklisted = r.blacklisted
      glyphFilterLoaded = true
    } catch {}
  }

  async function loadAndShowModifiers() {
    try {
      const m = await api.modifiers(name)
      const pct = (v: unknown) => v != null ? String(((v as number) - 1) * 100) : ''
      modifiersPanel = {
        weapon_element: (m.weapon_element as string) || '',
        crit_damage:    pct(m.crit_damage),
        crit_chance:    pct(m.crit_chance),
        bounty:         pct(m.bounty_talisman),
        prey:           pct(m.prey_damage),
      }
    } catch {}
    showModifiers = true
  }

  async function saveModifiersPanel(andRerun = false) {
    modifiersSaving = true
    error = ''
    try {
      const body: Record<string, unknown> = {}
      if (modifiersPanel.weapon_element) body.weapon_element = modifiersPanel.weapon_element
      if (modifiersPanel.crit_damage !== '') body.crit_damage = parseFloat(modifiersPanel.crit_damage) / 100 + 1
      if (modifiersPanel.crit_chance !== '')  body.crit_chance  = parseFloat(modifiersPanel.crit_chance) / 100 + 1
      if (modifiersPanel.bounty !== '')       body.bounty        = parseFloat(modifiersPanel.bounty) / 100 + 1
      if (modifiersPanel.prey !== '')         body.prey          = parseFloat(modifiersPanel.prey) / 100 + 1
      await api.putModifiers(name, body)
      if (andRerun) {
        showModifiers = false
        await resetAndRun('damage_summary')
      } else {
        modifiersSaved = true
        setTimeout(() => { modifiersSaved = false }, 2000)
      }
    } catch (e: unknown) { error = String(e) }
    finally { modifiersSaving = false }
  }

  async function runOcrSample() {
    error = ''
    try {
      const { task_id } = await api.runStep(name, 'ocr_sample')
      const task = await api.task(task_id)
      tasks = { ...tasks, ocr_sample: task }
    } catch (e: unknown) { error = String(e) }
  }

  async function learnFromSample() {
    error = ''
    try {
      const { task_id } = await api.learnFromSample(name)
      const task = await api.task(task_id)
      tasks = { ...tasks, learn_word_glyphs: task }
    } catch (e: unknown) { error = String(e) }
  }

  async function loadCalibrationData() {
    try {
      ;[calibrationData, gameWindows] = await Promise.all([api.calibration(name), api.windows(name)])
    } catch {}
  }

  async function openCalibration() {
    calOpening = true
    error = ''
    try {
      await api.runStep(name, 'calibrate', { bgExtend: calBgExtend })
      // Poll until calibrate.py's HTTP server is up, then open the UI in a new tab
      for (let i = 0; i < 30; i++) {
        await new Promise(r => setTimeout(r, 500))
        const { ready } = await api.calibrateReady()
        if (ready) { window.open('/api/calibrate/ui', '_blank'); break }
      }
    } catch (e: unknown) {
      error = String(e)
    } finally {
      calOpening = false
    }
  }

  // Per-step pending input (parsed from sentinel log lines)
  let pendingInput: Record<string, WebUiInputNeeded> = {}

  // Form state
  let playerPickChoice: string = ''
  let entityChoices: Record<string, { kind: 'player' | 'creature'; corrected: string }> = {}
  let modifiersForm = { weapon_element: '', crit_damage: '', crit_chance: '', bounty: '', prey: '' }
  let summonsChoices: Record<string, boolean> = {}

  // Steps that spawn non-interactively without any extra setup
  const FULLY_AUTO = new Set(['frame_harvest', 'overlap_crops', 'run_ocr', 'loot_summary'])

  // Tag editor
  let tagDraft: { dungeon: string; party: string; level: string; tags: string[]; notes: string } | null = null
  let tagSaving = false
  let tagSaved = false
  let newTag = ''

  function initTagDraft(v: VideoRecord) {
    tagDraft = {
      dungeon: v.dungeon,
      party:   v.party,
      level:   v.level != null ? String(v.level) : '',
      tags:    [...v.tags],
      notes:   v.notes,
    }
  }

  function addTag() {
    const t = newTag.trim()
    if (!t || !tagDraft) return
    if (!tagDraft.tags.includes(t)) tagDraft = { ...tagDraft, tags: [...tagDraft.tags, t] }
    newTag = ''
  }

  function removeTag(i: number) {
    if (!tagDraft) return
    tagDraft = { ...tagDraft, tags: tagDraft.tags.filter((_, idx) => idx !== i) }
  }

  async function saveTags() {
    if (!tagDraft) return
    addTag() // commit any partially-typed tag
    tagSaving = true
    try {
      const patch: Record<string, unknown> = {
        dungeon: tagDraft.dungeon,
        party:   tagDraft.party,
        level:   tagDraft.level !== '' ? parseInt(tagDraft.level) : null,
        tags:    tagDraft.tags,
        notes:   tagDraft.notes,
      }
      await api.updateTags(name, patch as Parameters<typeof api.updateTags>[1])
      tagSaved = true
      setTimeout(() => tagSaved = false, 2000)
      await load()
    } catch (e: unknown) {
      error = String(e)
    } finally {
      tagSaving = false
    }
  }

  async function load() {
    try {
      ;[video, steps] = await Promise.all([api.video(name), api.steps()])
      if (!tagDraft && video) initTagDraft(video)
    } catch (e: unknown) {
      error = String(e)
    }
  }

  async function refreshTask(step: string) {
    const t = tasks[step]
    if (!t) return
    try {
      const prev = t.status
      const updated = await api.task(t.task_id)
      tasks = { ...tasks, [step]: updated }
      checkSentinel(step, tasks[step])
      if (step === 'learn_word_glyphs' && prev === 'running' && updated.status === 'done') {
        await loadGlyphCandidates()
      }
      if (step === 'ocr_sample' && prev === 'running' && updated.status === 'done') {
        await loadOcrSample()
        await loadGlyphFilter()
      }
    } catch {}
  }

  function checkSentinel(step: string, task: TaskSnapshot) {
    if (task.returncode !== 2) return
    for (const line of [...task.log].reverse()) {
      if (line.startsWith('{"WEBUI_INPUT_NEEDED"')) {
        try {
          const parsed: WebUiInputNeeded = JSON.parse(line)
          // Only seed form state the first time this input appears — the poll
          // loop re-runs checkSentinel every tick, and re-seeding would wipe any
          // choices the user has made in the open form.
          const isNew = !pendingInput[step]
          pendingInput = { ...pendingInput, [step]: parsed }
          if (isNew) initFormState(step, parsed)
        } catch {}
        break
      }
    }
  }

  function initFormState(step: string, input: WebUiInputNeeded) {
    if (input.WEBUI_INPUT_NEEDED === 'player_pick' && input.candidates?.length) {
      playerPickChoice = input.candidates[0][0]
    }
    if (input.WEBUI_INPUT_NEEDED === 'entity_classify' && input.unclassified) {
      entityChoices = Object.fromEntries(
        input.unclassified.map(u => [u.name, { kind: 'player', corrected: '' }])
      )
    }
    if (input.WEBUI_INPUT_NEEDED === 'summons' && input.creatures) {
      summonsChoices = Object.fromEntries(input.creatures.map(c => [c, false]))
    }
  }

  async function loadActiveTasks() {
    try {
      const all = await api.allTasks()
      const mine = all.filter(t => t.video === name)
      const byStep: Record<string, TaskSnapshot> = {}
      for (const t of mine) {
        const existing = byStep[t.step]
        if (!existing || t.started_at > existing.started_at) byStep[t.step] = t
      }
      tasks = { ...tasks, ...byStep }
      for (const step of Object.keys(byStep)) checkSentinel(step, byStep[step])
    } catch {}
  }

  onMount(() => {
    load()
    loadActiveTasks()
    loadGlyphFilter()
    timer = setInterval(async () => {
      await load()
      for (const step of Object.keys(tasks)) await refreshTask(step)
    }, 2000)
  })
  onDestroy(() => clearInterval(timer))

  async function runStep(step: string) {
    error = ''
    pendingInput = { ...pendingInput }
    delete pendingInput[step]
    try {
      const { task_id } = await api.runStep(name, step)
      const task = await api.task(task_id)
      tasks = { ...tasks, [step]: task }
      checkSentinel(step, task)
    } catch (e: unknown) {
      error = String(e)
    }
  }

  async function resetAndRun(step: string) {
    error = ''
    try {
      await api.resetStep(name, step)
      await load()
      await runStep(step)
    } catch (e: unknown) {
      error = String(e)
    }
  }

  async function cancel(step: string) {
    const t = tasks[step]
    if (!t) return
    try {
      await api.cancelTask(t.task_id)
      const updated = await api.task(t.task_id)
      tasks = { ...tasks, [step]: updated }
    } catch (e: unknown) {
      error = String(e)
    }
  }

  // ── Form submit handlers ──────────────────────────────────────────────────

  async function submitPlayerPick(step: string) {
    try {
      await api.putEntityMap(name, { you: playerPickChoice })
      delete pendingInput[step]
      pendingInput = { ...pendingInput }
      await runStep(step)
    } catch (e: unknown) { error = String(e) }
  }

  async function submitEntityClassify(step: string) {
    const entities: Record<string, string> = {}
    const corrected: Record<string, string> = {}
    for (const [n, v] of Object.entries(entityChoices)) {
      entities[n] = v.kind
      if (v.kind === 'creature' && v.corrected.trim()) corrected[n] = v.corrected.trim()
    }
    try {
      await api.putEntityMap(name, { entities, corrected })
      delete pendingInput[step]
      pendingInput = { ...pendingInput }
      await runStep(step)
    } catch (e: unknown) { error = String(e) }
  }

  async function submitModifiers(step: string) {
    const body: Record<string, unknown> = {}
    if (modifiersForm.weapon_element) body.weapon_element = modifiersForm.weapon_element
    if (modifiersForm.crit_damage)  body.crit_damage  = parseFloat(modifiersForm.crit_damage) / 100 + 1
    if (modifiersForm.crit_chance)  body.crit_chance  = parseFloat(modifiersForm.crit_chance) / 100 + 1
    if (modifiersForm.bounty)       body.bounty        = parseFloat(modifiersForm.bounty) / 100 + 1
    if (modifiersForm.prey)         body.prey          = parseFloat(modifiersForm.prey) / 100 + 1
    try {
      await api.putModifiers(name, body)
      delete pendingInput[step]
      pendingInput = { ...pendingInput }
      await runStep(step)
    } catch (e: unknown) { error = String(e) }
  }

  async function reclassifySummons(step: string) {
    error = ''
    try {
      await api.deleteSummons(name)
      delete pendingInput[step]
      pendingInput = { ...pendingInput }
      await runStep(step)
    } catch (e: unknown) { error = String(e) }
  }

  async function submitSummons(step: string) {
    const summons = Object.entries(summonsChoices).filter(([, v]) => v).map(([k]) => k)
    try {
      await api.putSummons(name, summons)
      delete pendingInput[step]
      pendingInput = { ...pendingInput }
      await runStep(step)
    } catch (e: unknown) { error = String(e) }
  }

  // ── Helpers ───────────────────────────────────────────────────────────────

  function stepStatus(step: string): string {
    const t = tasks[step]
    if (t?.status === 'running') return 'running'
    if (t?.status === 'done')    return 'done'
    if (t?.status === 'failed' && t.returncode !== 2) return 'failed'
    return video?.status[step] ?? 'not_started'
  }

  // Reactive map so Svelte re-derives statuses whenever tasks or video changes.
  $: stepStatuses = Object.fromEntries(steps.map(s => [s, stepStatus(s)]))

  function formatDuration(t: TaskSnapshot): string {
    const end = t.ended_at ?? Date.now() / 1000
    const secs = Math.round(end - t.started_at)
    return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`
  }

  function isRunnable(step: string): boolean {
    return FULLY_AUTO.has(step) || step === 'postprocess' || step === 'damage_summary'
  }
</script>

<div class="container">
  <button class="back-btn" on:click={onBack}>← Back</button>
  <h1>{name}</h1>

  {#if error}
    <p class="error">{error}</p>
  {/if}

  {#if video}
    <div class="main-layout">

    <!-- ── Frame column ───────────────────────────────────────────────────── -->
    <div class="panel-col col-frame" class:is-collapsed={!colFrameOpen}>
      <button class="col-header" on:click={() => colFrameOpen = !colFrameOpen}>
        <span class="col-title">Frame</span>
        <span class="col-chevron">{colFrameOpen ? '◀' : '▶'}</span>
      </button>
      <div class="col-body" hidden={!colFrameOpen}>
        <img
          class="thumbnail"
          src="/api/videos/{encodeURIComponent(name)}/thumbnail"
          alt="mid-video frame"
        />
      </div>
    </div> <!-- /col-frame -->

    <!-- ── Pipeline steps column ─────────────────────────────────────────── -->
    <div class="panel-col col-steps" class:is-collapsed={!colStepsOpen}>
      <button class="col-header" on:click={() => colStepsOpen = !colStepsOpen}>
        <span class="col-title">Pipeline</span>
        <span class="col-chevron">{colStepsOpen ? '◀' : '▶'}</span>
      </button>
      {#if colStepsOpen}
    {#if tagDraft}
      <div class="tag-form">
        <label>Dungeon<input bind:value={tagDraft.dungeon} /></label>
        <label>Party
          <select bind:value={tagDraft.party}>
            <option value="">—</option>
            <option value="solo">solo</option>
            <option value="duo">duo</option>
            <option value="team">team</option>
          </select>
        </label>
        <label>Level<input type="number" bind:value={tagDraft.level} /></label>
        <label class="tags-label">Tags
          <div class="tag-chips-field">
            {#each tagDraft.tags as tag, i}
              <span class="tag-chip">{tag}<button class="tag-del" on:click|preventDefault={() => removeTag(i)}>×</button></span>
            {/each}
            <input
              class="tag-new-input"
              bind:value={newTag}
              placeholder={tagDraft.tags.length === 0 ? 'Add tag…' : ''}
              on:keydown={e => { if (e.key === 'Enter') { e.preventDefault(); addTag() } if (e.key === 'Backspace' && newTag === '') removeTag(tagDraft!.tags.length - 1) }}
            />
          </div>
        </label>
        <label class="notes-label">Notes<input bind:value={tagDraft.notes} /></label>
        <button class="btn btn-save" on:click={saveTags} disabled={tagSaving}>
          {tagSaved ? '✓ Saved' : tagSaving ? 'Saving…' : 'Save'}
        </button>
      </div>
    {/if}

    <div class="steps">
      {#each steps as step}
        {@const st = stepStatuses[step] ?? 'not_started'}
        {@const task = tasks[step]}
        {@const pending = pendingInput[step]}

        <div class="step-card"
             class:has-panel={pending || (step === 'learn_word_glyphs' && showGlyphReviewer) || (step === 'run_ocr' && (showOcrSample || showGlyphFilter)) || (step === 'damage_summary' && showModifiers)}
             class:status-done={st === 'done'}
             class:status-running={st === 'running'}
             class:status-failed={st === 'failed'}>
          <div class="step-header">
            <StatusBadge status={st} {step} />
            <span class="step-name">{step}</span>
            {#if task}
              <span class="step-dur">{formatDuration(task)}</span>
            {/if}
            <div class="step-actions">
              {#if st === 'running'}
                <button class="btn btn-cancel" on:click={() => cancel(step)}>Cancel</button>
              {:else if step === 'calibrate'}
                <button class="btn btn-run" on:click={openCalibration} disabled={calOpening}>
                  {calOpening ? 'Starting…' : st === 'done' ? 'Re-calibrate' : 'Calibrate'}
                </button>
                <label class="cal-extend" title="If the default window has no fully empty frame, keep scanning this many extra seconds for the background.">
                  +<input type="number" min="0" step="5" bind:value={calBgExtend} disabled={calOpening} />s
                </label>
              {:else if step === 'learn_word_glyphs'}
                <button class="btn {st === 'done' ? 'btn-rerun' : 'btn-run'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
                  {st === 'done' ? 'Re-scan' : 'Scan'}
                </button>
                {#if st === 'done' || glyphCandidates.length > 0}
                  <button class="btn btn-view" on:click={() => { showGlyphReviewer = !showGlyphReviewer; if (showGlyphReviewer && glyphCandidates.length === 0) loadGlyphCandidates() }}>
                    {showGlyphReviewer ? 'Hide' : 'Review'}
                  </button>
                {/if}
              {:else if step === 'run_ocr'}
                <button class="btn {st === 'done' ? 'btn-rerun' : 'btn-run'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
                  {st === 'done' ? 'Re-run' : 'Run'}
                </button>
                <button class="btn btn-sample"
                  on:click={tasks['ocr_sample']?.status === 'running' ? undefined : runOcrSample}
                  disabled={tasks['ocr_sample']?.status === 'running'}>
                  {tasks['ocr_sample']?.status === 'running' ? 'Sampling…' : 'Sample OCR'}
                </button>
                {#if ocrSampleFrames.length > 0 || showOcrSample}
                  <button class="btn btn-view" on:click={() => { showOcrSample = !showOcrSample; if (showOcrSample && ocrSampleFrames.length === 0) loadOcrSample() }}>
                    {showOcrSample ? 'Hide' : 'Results'}
                  </button>
                {/if}
                {#if glyphFilterLoaded && glyphMatches.length > 0}
                  <button class="btn btn-view" on:click={() => { showGlyphFilter = !showGlyphFilter }}>
                    {showGlyphFilter ? 'Hide filter' : 'Glyph Filter'}
                    {#if glyphBlacklisted.length > 0}
                      <span class="filter-badge">{glyphBlacklisted.length}</span>
                    {/if}
                  </button>
                {/if}
              {:else if step === 'damage_summary'}
                <button class="btn {st === 'done' ? 'btn-rerun' : 'btn-run'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
                  {st === 'done' ? 'Re-run' : 'Run'}
                </button>
                <button class="btn btn-view" on:click={() => showModifiers ? (showModifiers = false) : loadAndShowModifiers()}>
                  {showModifiers ? 'Hide modifiers' : 'Modifiers'}
                </button>
                <button class="btn btn-view" on:click={() => reclassifySummons(step)}>
                  Summons
                </button>
              {:else if isRunnable(step)}
                <button class="btn {st === 'done' ? 'btn-rerun' : 'btn-run'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
                  {st === 'done' ? 'Re-run' : 'Run'}
                </button>
              {:else}
                <button class="btn btn-disabled" disabled title="Not yet supported">Run</button>
              {/if}
              {#if step === 'calibrate' && st === 'done'}
                <button class="btn btn-view" on:click={() => { showCalibrationResult = !showCalibrationResult; if (showCalibrationResult) loadCalibrationData() }}>
                  {showCalibrationResult ? 'Hide' : 'View'}
                </button>
              {/if}
              {#if task}
                <button class="btn btn-log" on:click={() => activeLog = activeLog === step ? null : step}>
                  {activeLog === step ? 'Hide log' : 'Log'}
                </button>
              {/if}
            </div>
          </div>

          <!-- Calibration result viewer -->
          {#if step === 'calibrate' && showCalibrationResult}
            <div class="panel cal-result">
              {#each gameWindows.warnings as warning}
                <p class="cal-warning">{warning}</p>
              {/each}
              {#if calibrationData}
                <div class="cal-regions">
                  {#each Object.entries(calibrationData) as [region, coords]}
                    {@const c = coords as Record<string, number>}
                    <div class="cal-region">
                      <p class="cal-region-name">{region}</p>
                      <p class="cal-coords">x={c.x} y={c.y} w={c.w} h={c.h}</p>
                    </div>
                  {/each}
                </div>
              {/if}
              {#if gameWindows.windows.length > 0}
                <div class="cal-image-group">
                  <p class="cal-label">Game windows — {gameWindows.windows.length}</p>
                  <p class="cal-coords">{gameWindows.windows.map(w => w.title).join(' · ')}</p>
                  <img src="/api/videos/{encodeURIComponent(name)}/calibration/windows.png" alt="game windows" />
                </div>
              {/if}
              <div class="cal-images">
                {#each ['local_chat', 'server_log'] as region}
                  <div class="cal-image-group">
                    <p class="cal-label">Background — {region}</p>
                    <img src="/api/videos/{encodeURIComponent(name)}/calibration/bg_{region}.png" alt="bg {region}" />
                    <p class="cal-label">Line map — {region}</p>
                    <img src="/api/videos/{encodeURIComponent(name)}/calibration/linemap_{region}.png" alt="linemap {region}" />
                  </div>
                {/each}
              </div>
            </div>
          {/if}

          <!-- Glyph reviewer -->
          {#if step === 'learn_word_glyphs' && showGlyphReviewer && glyphCandidates.length > 0}
            <div class="panel">
              <GlyphReviewer
                candidates={glyphCandidates}
                onCommit={commitGlyphs}
                onCancel={() => (showGlyphReviewer = false)}
              />
            </div>
          {/if}

          <!-- Glyph filter panel -->
          {#if step === 'run_ocr' && showGlyphFilter && glyphMatches.length > 0}
            <div class="panel">
              <GlyphFilter
                {name}
                matched={glyphMatches}
                initialBlacklisted={glyphBlacklisted}
                onSaved={() => loadGlyphFilter()}
              />
            </div>
          {/if}

          <!-- OCR sample results -->
          {#if step === 'run_ocr' && showOcrSample && ocrSampleFrames.length > 0}
            <div class="panel ocr-sample-panel">
              <div class="sample-header">
                <span class="sample-title">OCR Sample — {ocrSampleFrames.length} frames</span>
                <span class="sample-legend"><span class="warn-badge">⚠</span> = suspicious line</span>
                <button class="btn btn-sample" on:click={learnFromSample}
                  disabled={tasks['learn_word_glyphs']?.status === 'running'}>
                  {tasks['learn_word_glyphs']?.status === 'running' ? 'Scanning…' : 'Learn glyphs from these frames'}
                </button>
              </div>
              {#each ocrSampleFrames as frame, fi}
                {@const hasWarning = frame.warnings.length > 0}
                <div class="sample-frame" class:sample-has-warning={hasWarning}>
                  <div class="sample-frame-header">
                    <span class="sample-ts">⏱ {frame.video_timestamp}</span>
                    <span class="sample-fn">frame {frame.frame_no}</span>
                    {#each frame.warnings as w}
                      <span class="sample-warn-chip">{w}</span>
                    {/each}
                  </div>
                  <img
                    class="sample-crop"
                    src={frame.frame_image_url}
                    alt="frame {frame.frame_no} crop"
                  />
                  <div class="sample-lines">
                    {#if frame.lines.length === 0}
                      <span class="sample-empty">(no text recognized)</span>
                    {:else}
                      {#each frame.lines as line}
                        <div class="sample-line" class:sample-line-warn={!line.has_timestamp && !line.is_continuation}>
                          {#if !line.has_timestamp && !line.is_continuation}
                            <span class="warn-badge" title="No game timestamp">⚠</span>
                          {/if}
                          <span class="sample-line-text">{line.text}</span>
                        </div>
                      {/each}
                    {/if}
                  </div>
                </div>
                {#if fi < ocrSampleFrames.length - 1}
                  <hr class="sample-divider" />
                {/if}
              {/each}
            </div>
          {/if}

          <!-- Modifiers panel -->
          {#if step === 'damage_summary' && showModifiers}
            <div class="panel form-panel">
              <p class="form-title">Damage modifiers</p>
              <div class="form-grid">
                <label>Weapon element
                  <select bind:value={modifiersPanel.weapon_element}>
                    <option value="">None</option>
                    <option value="D">Death</option>
                    <option value="H">Holy</option>
                    <option value="F">Fire</option>
                    <option value="I">Ice</option>
                    <option value="P">Physical</option>
                    <option value="N">Energy</option>
                    <option value="E">Earth</option>
                  </select>
                </label>
                <label>Crit damage bonus %<input type="number" step="0.1" bind:value={modifiersPanel.crit_damage} placeholder="e.g. 50" /></label>
                <label>Crit chance bonus %<input type="number" step="0.1" bind:value={modifiersPanel.crit_chance} placeholder="e.g. 10" /></label>
                <label>Bounty talisman %<input type="number" step="0.1" bind:value={modifiersPanel.bounty} placeholder="e.g. 0" /></label>
                <label>Prey damage %<input type="number" step="0.1" bind:value={modifiersPanel.prey} placeholder="e.g. 25" /></label>
              </div>
              <div class="mods-actions">
                <button class="btn btn-view" on:click={() => saveModifiersPanel(false)} disabled={modifiersSaving}>
                  {modifiersSaved ? '✓ Saved' : modifiersSaving ? 'Saving…' : 'Save'}
                </button>
                <button class="btn btn-run" on:click={() => saveModifiersPanel(true)} disabled={modifiersSaving}>
                  Save &amp; Re-run
                </button>
              </div>
            </div>
          {/if}

          <!-- Player pick form -->
          {#if pending?.WEBUI_INPUT_NEEDED === 'player_pick'}
            <div class="panel form-panel">
              <p class="form-title">Which character is you?</p>
              {#each (pending.candidates ?? []) as [cname, count]}
                <label class="radio-row">
                  <input type="radio" bind:group={playerPickChoice} value={cname} />
                  {cname} <span class="count">({count}×)</span>
                </label>
              {/each}
              <button class="btn btn-run" on:click={() => submitPlayerPick(step)}>Save &amp; Run</button>
            </div>
          {/if}

          <!-- Entity classify form -->
          {#if pending?.WEBUI_INPUT_NEEDED === 'entity_classify'}
            <div class="panel form-panel">
              <p class="form-title">Classify unmatched entities</p>
              {#each (pending.unclassified ?? []) as { name: ename, count }}
                <div class="entity-row">
                  <span class="entity-name">{ename} <span class="count">({count}×)</span></span>
                  <label><input type="radio" bind:group={entityChoices[ename].kind} value="player" /> Player</label>
                  <label><input type="radio" bind:group={entityChoices[ename].kind} value="creature" /> Creature</label>
                  {#if entityChoices[ename]?.kind === 'creature'}
                    <input class="corrected-input" placeholder="Corrected name (optional)"
                           bind:value={entityChoices[ename].corrected} />
                  {/if}
                </div>
              {/each}
              <button class="btn btn-run" on:click={() => submitEntityClassify(step)}>Save &amp; Run</button>
            </div>
          {/if}

          <!-- Modifiers form -->
          {#if pending?.WEBUI_INPUT_NEEDED === 'modifiers'}
            <div class="panel form-panel">
              <p class="form-title">Weapon &amp; modifier settings</p>
              <div class="form-grid">
                <label>Weapon element
                  <select bind:value={modifiersForm.weapon_element}>
                    <option value="">None</option>
                    <option value="D">Death</option>
                    <option value="H">Holy</option>
                    <option value="F">Fire</option>
                    <option value="I">Ice</option>
                    <option value="P">Physical</option>
                    <option value="N">Energy</option>
                    <option value="E">Earth</option>
                  </select>
                </label>
                <label>Crit damage bonus %<input type="number" step="0.1" bind:value={modifiersForm.crit_damage} placeholder="e.g. 50" /></label>
                <label>Crit chance bonus %<input type="number" step="0.1" bind:value={modifiersForm.crit_chance} placeholder="e.g. 10" /></label>
                <label>Bounty talisman %<input type="number" step="0.1" bind:value={modifiersForm.bounty} placeholder="e.g. 0" /></label>
                <label>Prey damage %<input type="number" step="0.1" bind:value={modifiersForm.prey} placeholder="e.g. 25" /></label>
              </div>
              <button class="btn btn-run" on:click={() => submitModifiers(step)}>Save &amp; Run</button>
            </div>
          {/if}

          <!-- Summons form -->
          {#if pending?.WEBUI_INPUT_NEEDED === 'summons'}
            <div class="panel form-panel">
              <p class="form-title">Which creatures are summons? (will be excluded)</p>
              {#each (pending.creatures ?? []) as creature}
                <label class="radio-row">
                  <input type="checkbox" bind:checked={summonsChoices[creature]} />
                  {creature}
                </label>
              {/each}
              <button class="btn btn-run" on:click={() => submitSummons(step)}>Save &amp; Run</button>
            </div>
          {/if}
        </div>

        <!-- Log panel (outside step-card so it doesn't nest) -->
        {#if activeLog === step && task}
          <div class="log-panel">
            <div class="log-header">
              <strong>{step}</strong>
              <span class="log-status">{task.status}</span>
              <span class="log-cmd">{task.cmd}</span>
            </div>
            <pre class="log-body">{task.log.join('\n') || '(no output yet)'}</pre>
          </div>
        {/if}
      {/each}
    </div>

    {#if video.status['damage_summary'] === 'done'}
      <div class="report-link">
        <button class="report-btn" on:click={() => (showReport = true)}>
          Open Battle Report →
        </button>
      </div>
    {/if}
      {/if} <!-- /colStepsOpen -->
    </div> <!-- /col-steps -->

    <!-- ── Build & proficiency column ────────────────────────────────────── -->
    <div class="panel-col col-build" class:is-collapsed={!colBuildOpen}>
      <button class="col-header" on:click={() => colBuildOpen = !colBuildOpen}>
        <span class="col-title">Build</span>
        <span class="col-chevron">{colBuildOpen ? '◀' : '▶'}</span>
      </button>
      <!-- hidden not destroyed, so weapon selection + lock state survive collapse -->
      <div class="col-body" hidden={!colBuildOpen}>
        <BuildPanel {name} />
        <div class="build-spacer">
          <WeaponProficiency {name} />
        </div>
      </div>
    </div> <!-- /col-build -->

    </div> <!-- /main-layout -->

  {:else if !error}
    <p>Loading…</p>
  {/if}
</div>

{#if showReport}
  <BattleReport {name} onClose={() => (showReport = false)} />
{/if}

<style>
  .container { padding: 1.75rem 2rem; max-width: 100%; }

  /* ── Three-column layout ─────────────────────────────────────────────── */
  .main-layout {
    display: flex;
    flex-direction: row;
    align-items: start;
    gap: 1.5rem;
  }

  .panel-col {
    display: flex;
    flex-direction: column;
    gap: 0.6rem;
    flex-shrink: 0;
    min-width: 0;
  }
  .panel-col.is-collapsed { gap: 0; }

  /* Pipeline steps: fixed width, scrolls with the page */
  .col-steps { width: 500px; }
  .col-steps.is-collapsed { width: auto; }

  /* Frame: flexible, sticks to viewport top while steps scroll */
  .col-frame { flex: 1 1 240px; min-width: 180px; position: sticky; top: 1rem; }
  .col-frame.is-collapsed { flex: 0 0 auto; min-width: auto; }

  /* Build: auto-sized to content; proficiency table scrolls internally */
  .col-build { width: auto; }
  .col-build.is-collapsed { width: auto; }

  /* Collapse toggle header (acts as a button for the whole header row) */
  .col-header {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    padding: 0.28rem 0.65rem;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    cursor: pointer;
    width: 100%;
    text-align: left;
    transition: background 0.12s;
    flex-shrink: 0;
  }
  .panel-col.is-collapsed .col-header { width: auto; }
  .col-header:hover { background: var(--surface2); }

  .col-title {
    flex: 1;
    font-size: 0.68rem;
    font-weight: 700;
    color: var(--text3);
    text-transform: uppercase;
    letter-spacing: 0.07em;
  }
  .col-chevron { font-size: 0.6rem; color: var(--text3); }

  .build-spacer { margin-top: 1.25rem; }

  /* hidden attribute hides content without destroying the component */
  .col-body[hidden] { display: none; }

  .back-btn { background: none; border: none; cursor: pointer; color: var(--text3);
              font-size: 0.82rem; margin-bottom: 0.75rem; padding: 0;
              transition: color 0.15s; display: inline-flex; align-items: center; gap: 0.3rem; }
  .back-btn:hover { color: var(--text2); }

  h1 { margin: 0 0 1.25rem; font-size: 1.3rem; font-weight: 700; word-break: break-all;
       color: var(--text); letter-spacing: -0.01em; }

  .thumbnail { display: block; width: 100%; border-radius: 8px;
               border: 1px solid var(--border); }

  /* ── Tag form ─────────────────────────────────────────────────────────── */
  .tag-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.75rem;
              margin-bottom: 1rem; background: var(--surface); border: 1px solid var(--border);
              border-radius: 8px; padding: 0.9rem 1rem; }
  .tag-form label { display: flex; flex-direction: column; gap: 0.25rem; font-size: 0.72rem;
                    font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text3); }
  .tag-form input, .tag-form select {
    background: var(--bg); border: 1px solid var(--border2); border-radius: 5px;
    padding: 0.3rem 0.5rem; font-size: 0.85rem; color: var(--text);
    transition: border-color 0.15s;
  }
  .tag-form input:focus, .tag-form select:focus { outline: none; border-color: var(--blue); }
  .tag-form select option { background: var(--surface); }
  .tag-chips-field {
    display: flex; flex-wrap: wrap; align-items: center; gap: 0.3rem;
    background: var(--bg); border: 1px solid var(--border2); border-radius: 5px;
    padding: 0.25rem 0.4rem; min-width: 14rem; cursor: text;
    transition: border-color 0.15s;
  }
  .tag-chips-field:focus-within { border-color: var(--blue); }
  .tag-chip {
    display: inline-flex; align-items: center; gap: 0.2rem;
    background: rgba(59,130,246,0.15); border: 1px solid rgba(59,130,246,0.3);
    color: #93c5fd; border-radius: 4px; padding: 0.1rem 0.35rem;
    font-size: 0.78rem; font-weight: 500; white-space: nowrap;
  }
  .tag-del {
    background: none; border: none; color: #93c5fd; cursor: pointer;
    font-size: 0.8rem; padding: 0; line-height: 1; opacity: 0.6;
    transition: opacity 0.1s;
  }
  .tag-del:hover { opacity: 1; }
  .tag-new-input {
    background: none; border: none; outline: none; color: var(--text);
    font-size: 0.85rem; min-width: 6rem; flex: 1; padding: 0.1rem 0;
  }
  .notes-label input { width: 18rem; }

  .btn-save { background: var(--blue); color: #fff; border: none; border-radius: 5px;
              padding: 0.35rem 1rem; font-size: 0.82rem; cursor: pointer; align-self: flex-end;
              font-weight: 500; transition: background 0.15s; }
  .btn-save:hover:not(:disabled) { background: var(--blue-d); }
  .btn-save:disabled { opacity: 0.6; cursor: default; }

  /* ── Step cards ───────────────────────────────────────────────────────── */
  .steps { display: flex; flex-direction: column; gap: 0.35rem; }

  .step-card { background: var(--surface); border: 1px solid var(--border);
               border-left: 3px solid var(--border); border-radius: 7px;
               padding: 0.55rem 0.85rem; transition: border-left-color 0.2s; }
  .step-card.status-done    { border-left-color: var(--green); }
  .step-card.status-running { border-left-color: var(--amber); }
  .step-card.status-failed  { border-left-color: var(--red); }
  .step-card.has-panel      { border-color: var(--border2); }

  .step-header { display: flex; align-items: center; gap: 0.65rem; }
  .step-name { flex: 1; font-size: 0.88rem; font-weight: 500; color: var(--text); }
  .step-dur  { font-size: 0.72rem; color: var(--text3); font-variant-numeric: tabular-nums; }
  .step-actions { display: flex; gap: 0.35rem; }

  /* ── Buttons ──────────────────────────────────────────────────────────── */
  .btn { border: none; border-radius: 5px; padding: 0.22rem 0.65rem; font-size: 0.78rem;
         cursor: pointer; font-weight: 500; transition: background 0.15s, opacity 0.15s; }
  .btn-run      { background: var(--blue); color: #fff; }
  .btn-run:hover { background: var(--blue-d); }
  .btn-rerun    { background: transparent; color: var(--text2); border: 1px solid var(--border2); }
  .btn-rerun:hover { background: var(--surface2); color: var(--text); }
  .btn-cancel   { background: rgba(239,68,68,0.2); color: #f87171; border: 1px solid rgba(239,68,68,0.3); }
  .btn-cancel:hover { background: rgba(239,68,68,0.32); }
  .btn-log      { background: var(--surface2); color: var(--text2); border: 1px solid var(--border); }
  .btn-log:hover { background: var(--border); }
  .btn-view     { background: var(--surface2); color: var(--text2); border: 1px solid var(--border); }
  .btn-view:hover { background: var(--border); }
  .btn-disabled { background: var(--surface2); color: var(--text3); border: 1px solid var(--border);
                  cursor: default; opacity: 0.6; }

  /* ── Panel (opens below step-header) ─────────────────────────────────── */
  .panel { margin-top: 0.75rem; border-top: 1px solid var(--border); padding-top: 0.75rem; }
  .form-panel { display: flex; flex-direction: column; gap: 0.6rem; }
  .form-title { font-weight: 600; font-size: 0.85rem; margin: 0; color: var(--text2); }
  .radio-row { display: flex; align-items: center; gap: 0.45rem; font-size: 0.85rem; color: var(--text2); }
  .count { color: var(--text3); font-size: 0.8rem; }

  .entity-row { display: flex; align-items: center; flex-wrap: wrap; gap: 0.5rem;
                font-size: 0.85rem; padding: 0.3rem 0; border-bottom: 1px solid var(--border); color: var(--text2); }
  .entity-name { flex: 0 0 12rem; font-weight: 500; color: var(--text); }
  .corrected-input { background: var(--bg); border: 1px solid var(--border2); border-radius: 4px;
                     padding: 0.18rem 0.4rem; font-size: 0.8rem; color: var(--text); width: 12rem; }
  .corrected-input:focus { outline: none; border-color: var(--blue); }

  .form-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(165px, 1fr)); gap: 0.6rem; }
  .form-grid label { display: flex; flex-direction: column; gap: 0.25rem; font-size: 0.78rem;
                     font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; color: var(--text3); }
  .form-grid input, .form-grid select {
    background: var(--bg); border: 1px solid var(--border2); border-radius: 5px;
    padding: 0.28rem 0.45rem; font-size: 0.85rem; color: var(--text);
  }
  .form-grid input:focus, .form-grid select:focus { outline: none; border-color: var(--blue); }
  .form-grid select option { background: var(--surface); }

  /* ── Log panel ────────────────────────────────────────────────────────── */
  .log-panel { margin-top: 0.3rem; border: 1px solid var(--border); border-radius: 7px; overflow: hidden; }
  .log-header { display: flex; align-items: center; gap: 0.75rem; background: var(--surface);
                border-bottom: 1px solid var(--border); padding: 0.45rem 0.85rem; font-size: 0.78rem; }
  .log-status { font-weight: 700; color: var(--text2); }
  .log-cmd { color: var(--text3); font-family: monospace; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .log-body { background: #0d1117; color: #c9d1d9; padding: 0.85rem 1rem; margin: 0;
              overflow-x: auto; font-size: 0.74rem; line-height: 1.5; max-height: 420px;
              overflow-y: auto; white-space: pre-wrap; font-family: 'Cascadia Code', 'Fira Mono', monospace; }

  /* ── Calibration extend control ──────────────────────────────────────── */
  .cal-extend { display: inline-flex; align-items: center; gap: 0.15rem;
                font-size: 0.78rem; color: var(--text3); cursor: help; }
  .cal-extend input { width: 3.2rem; padding: 0.15rem 0.3rem; font-size: 0.78rem;
                      background: var(--bg); color: var(--text);
                      border: 1px solid var(--border2); border-radius: 4px; }

  /* ── Calibration result ──────────────────────────────────────────────── */
  .cal-result { display: flex; flex-direction: column; gap: 0.85rem; }
  .cal-regions { display: flex; gap: 2.5rem; flex-wrap: wrap; font-size: 0.82rem; }
  .cal-region-name { font-weight: 600; margin: 0 0 0.2rem; text-transform: capitalize; color: var(--text2); }
  .cal-coords { margin: 0; color: var(--text3); font-family: monospace; }
  .cal-images { display: flex; gap: 1.5rem; flex-wrap: wrap; }
  .cal-image-group { display: flex; flex-direction: column; gap: 0.35rem; }
  .cal-warning { margin: 0; font-size: 0.8rem; color: #f59e0b; }
  .cal-label { margin: 0; font-size: 0.72rem; font-weight: 600; color: var(--text3);
               text-transform: capitalize; text-transform: uppercase; letter-spacing: 0.05em; }
  .cal-image-group img { max-width: 100%; border: 1px solid var(--border); border-radius: 5px; display: block; }

  /* ── Sample button ───────────────────────────────────────────────────── */
  .btn-sample { background: var(--surface2); color: var(--text2); border: 1px solid var(--border); }
  .btn-sample:hover:not(:disabled) { background: var(--border); }
  .btn-sample:disabled { opacity: 0.55; cursor: default; }

  .filter-badge {
    background: rgba(239,68,68,0.85); color: #fff;
    border-radius: 9px; padding: 0 0.3rem;
    font-size: 0.65rem; font-weight: 700; line-height: 1.5; vertical-align: middle;
  }

  /* ── OCR sample panel ────────────────────────────────────────────────── */
  .ocr-sample-panel { display: flex; flex-direction: column; gap: 0.85rem; }

  .sample-header { display: flex; align-items: center; gap: 1rem; margin-bottom: 0.1rem; }
  .sample-title  { font-size: 0.82rem; font-weight: 600; color: var(--text2); }
  .sample-legend { font-size: 0.74rem; color: var(--text3); }

  .sample-frame { display: flex; flex-direction: column; gap: 0.45rem; }

  .sample-frame-header { display: flex; align-items: center; gap: 0.55rem; font-size: 0.76rem; }
  .sample-ts { font-family: monospace; font-weight: 600; color: var(--text2); }
  .sample-fn { color: var(--text3); }

  .sample-warn-chip { background: rgba(245,158,11,0.18); color: var(--amber);
                      border: 1px solid rgba(245,158,11,0.35); border-radius: 4px;
                      padding: 0.05rem 0.4rem; font-size: 0.72rem; font-weight: 600; }

  .sample-crop { display: block; width: 100%; height: auto;
                 border: 1px solid var(--border); border-radius: 5px;
                 background: #000; }

  .sample-lines { display: flex; flex-direction: column; gap: 0.12rem; }
  .sample-line  { display: flex; align-items: baseline; gap: 0.35rem; font-size: 0.76rem;
                  font-family: 'Cascadia Code', 'Fira Mono', monospace; color: var(--text2); }
  .sample-line-warn { color: var(--amber); }
  .sample-line-text { word-break: break-all; }
  .sample-empty { font-size: 0.78rem; color: var(--text3); font-style: italic; }

  .warn-badge { font-size: 0.75rem; }
  .sample-divider { border: none; border-top: 1px solid var(--border); margin: 0.25rem 0; }

  .mods-actions { display: flex; gap: 0.5rem; margin-top: 0.25rem; }

  /* ── Report button ───────────────────────────────────────────────────── */
  .report-link { margin-top: 1.5rem; }
  .report-btn { color: var(--blue); font-size: 0.88rem; cursor: pointer;
                background: transparent; padding: 0.4rem 0.85rem;
                border: 1px solid var(--blue); border-radius: 6px;
                transition: background 0.15s; }
  .report-btn:hover { background: rgba(59,130,246,0.12); }

  .error { color: var(--red); font-size: 0.85rem; background: rgba(239,68,68,0.1);
           border: 1px solid rgba(239,68,68,0.25); border-radius: 5px; padding: 0.5rem 0.75rem; }
</style>
