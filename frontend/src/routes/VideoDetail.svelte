<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type VideoRecord, type TaskSnapshot, type WebUiInputNeeded, type OcrSampleFrame, type GlyphMatchItem, type GameWindows, type HuntSummary } from '../lib/api'
  import { live } from '../lib/live'
  import BuildPanel from '../lib/BuildPanel.svelte'
  import WeaponProficiency from '../lib/WeaponProficiency.svelte'
  import StatusBadge from '../lib/StatusBadge.svelte'
  import GlyphReviewer from '../lib/GlyphReviewer.svelte'
  import GlyphFilter from '../lib/GlyphFilter.svelte'
  import BattleReport from '../lib/BattleReport.svelte'
  import HuntOverview from '../lib/HuntOverview.svelte'
  import VideoHeader from '../lib/VideoHeader.svelte'
  import TaskProgress from '../lib/TaskProgress.svelte'
  import { isAnalysed, requiredSteps, stepLabel, STEP_INFO } from '../lib/steps'

  export let name: string
  /** From the URL: '', 'overview', 'pipeline', 'build' or 'report'. */
  export let section: string

  let video: VideoRecord | null = null
  let steps: string[] = []
  let tasks: Record<string, TaskSnapshot> = {}
  let activeLog: string | null = null   // step with log panel open
  let error = ''
  let timer: ReturnType<typeof setInterval>
  let stopLive: (() => void) | undefined

  const here = `#/videos/${encodeURIComponent(name)}`
  const TABS = [
    { key: 'overview', label: 'Overview' },
    { key: 'pipeline', label: 'Pipeline' },
    { key: 'build',    label: 'Build' },
  ]
  $: analysed = !!video && isAnalysed(video.status)
  // Decided once, on arrival: a run finishing must not pull the user off the
  // pipeline tab they are watching.
  let landing = ''
  $: if (video && !landing) landing = analysed ? 'overview' : 'pipeline'
  $: tab = TABS.some((t) => t.key === section) ? section : landing

  let summary: HuntSummary | null = null
  let summaryLoaded = false
  $: if (analysed) loadSummary()
  async function loadSummary() {
    try {
      summary = (await api.summaries())[name.replace(/\.[^.]+$/, '')] ?? null
    } catch (e: unknown) {
      error = String(e)
    } finally {
      summaryLoaded = true
    }
  }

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

  async function load() {
    try {
      ;[video, steps] = await Promise.all([api.video(name), api.steps()])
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
      if (step === 'damage_summary' && prev === 'running' && updated.status === 'done') await loadSummary()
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

  /** Pick up tasks started elsewhere, and drop ones a restarted backend lost. */
  function syncTasks(all: TaskSnapshot[]) {
    const mine = all.filter((t) => t.video === name)
    const next = { ...tasks }
    for (const [step, t] of Object.entries(tasks)) {
      // A task just started here may not be in the feed yet.
      const settled = Date.now() / 1000 - t.started_at > 5
      if (t.status === 'running' && settled && !mine.some((m) => m.task_id === t.task_id)) delete next[step]
    }
    for (const t of mine) {
      if (!next[t.step] || t.started_at > next[t.step].started_at) next[t.step] = t
    }
    tasks = next
  }

  onMount(() => {
    window.scrollTo(0, 0)
    load()
    stopLive = live.subscribe((l) => { if (l.online) syncTasks(l.tasks) })
    loadGlyphFilter()
    timer = setInterval(async () => {
      await load()
      for (const step of Object.keys(tasks)) await refreshTask(step)
    }, 2000)
  })
  onDestroy(() => { clearInterval(timer); stopLive?.() })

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

  function stepStatus(step: string, tasks: Record<string, TaskSnapshot>, video: VideoRecord | null): string {
    const t = tasks[step]
    if (t?.status === 'running') return 'running'
    if (t?.status === 'done')    return 'done'
    if (t?.status === 'failed' && t.returncode !== 2) return 'failed'
    return video?.status[step] ?? 'not_started'
  }

  // Reactive map so Svelte re-derives statuses whenever tasks or video changes.
  // The one step to run next gets the primary button.
  $: nextStep = requiredSteps(steps).find((s) => stepStatuses[s] !== 'done')
  $: stepStatuses = Object.fromEntries(steps.map(s => [s, stepStatus(s, tasks, video)]))

  function formatDuration(t: TaskSnapshot): string {
    const end = t.ended_at ?? Date.now() / 1000
    const secs = Math.round(end - t.started_at)
    return secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`
  }

  function isRunnable(step: string): boolean {
    return FULLY_AUTO.has(step) || step === 'postprocess' || step === 'damage_summary'
  }
</script>

<main>
  <a class="back" href="#/">← Recordings</a>

  {#if error}
    <p class="error" role="alert">{error}</p>
  {/if}

  {#if video}
    <VideoHeader {video} {analysed} reportHref="{here}/report" onSaved={load} />

    <!-- Tabs replace the URL instead of adding to it, so Back leaves the video. -->
    <nav class="tabs" aria-label="Sections">
      {#each TABS as t (t.key)}
        <a href="{here}/{t.key}" class:active={tab === t.key} aria-current={tab === t.key ? 'page' : undefined}
           on:click|preventDefault={() => location.replace(`${here}/${t.key}`)}>{t.label}</a>
      {/each}
    </nav>

    {#if tab === 'overview'}
      {#if summary}
        <HuntOverview {name} {summary} />
      {:else if !analysed || summaryLoaded}
        <div class="nothing">
          <p>{analysed ? 'No damage was found in this recording.' : 'This recording has not been analysed yet.'}</p>
          {#if !analysed}<a href="{here}/pipeline" on:click|preventDefault={() => location.replace(`${here}/pipeline`)}>Go to the pipeline</a>{/if}
        </div>
      {/if}
      <figure>
        <figcaption>Full frame, halfway through</figcaption>
        <img src={api.thumbnailUrl(name, 'full')} alt="Whole screen halfway through the recording" loading="lazy" />
      </figure>
    {:else if tab === 'pipeline'}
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
            <div class="step-name">
              {stepLabel(step)}{#if STEP_INFO[step]?.optional}<span class="optional">Optional</span>{/if}
              <span class="about">{STEP_INFO[step]?.about ?? ''}</span>
            </div>
            {#if task?.status === 'running'}<TaskProgress {task} />{/if}
            {#if task}
              <span class="step-dur">{formatDuration(task)}</span>
            {/if}
            <div class="step-actions">
              {#if st === 'running'}
                <button class="btn btn-cancel" on:click={() => cancel(step)}>Cancel</button>
              {:else if step === 'calibrate'}
                <button class="btn {step === nextStep ? 'btn-run' : 'btn-rerun'}" on:click={openCalibration} disabled={calOpening}>
                  {calOpening ? 'Starting…' : st === 'done' ? 'Re-calibrate' : 'Calibrate'}
                </button>
                <label class="cal-extend" title="If the default window has no fully empty frame, keep scanning this many extra seconds for the background.">
                  +<input type="number" min="0" step="5" bind:value={calBgExtend} disabled={calOpening} />s
                </label>
              {:else if step === 'learn_word_glyphs'}
                <button class="btn {step === nextStep ? 'btn-run' : 'btn-rerun'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
                  {st === 'done' ? 'Re-scan' : 'Scan'}
                </button>
                {#if st === 'done' || glyphCandidates.length > 0}
                  <button class="btn btn-view" on:click={() => { showGlyphReviewer = !showGlyphReviewer; if (showGlyphReviewer && glyphCandidates.length === 0) loadGlyphCandidates() }}>
                    {showGlyphReviewer ? 'Hide' : 'Review'}
                  </button>
                {/if}
              {:else if step === 'run_ocr'}
                <button class="btn {step === nextStep ? 'btn-run' : 'btn-rerun'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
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
                <button class="btn {step === nextStep ? 'btn-run' : 'btn-rerun'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
                  {st === 'done' ? 'Re-run' : 'Run'}
                </button>
                <button class="btn btn-view" on:click={() => showModifiers ? (showModifiers = false) : loadAndShowModifiers()}>
                  {showModifiers ? 'Hide modifiers' : 'Modifiers'}
                </button>
                <button class="btn btn-view" on:click={() => reclassifySummons(step)}>
                  Summons
                </button>
              {:else if isRunnable(step)}
                <button class="btn {step === nextStep ? 'btn-run' : 'btn-rerun'}" on:click={() => st === 'done' ? resetAndRun(step) : runStep(step)}>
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
              <strong>{stepLabel(step)}</strong>
              <span class="log-status">{task.status}</span>
              <span class="log-cmd">{task.cmd}</span>
            </div>
            <pre class="log-body">{task.log.join('\n') || '(no output yet)'}</pre>
          </div>
        {/if}
      {/each}
    </div>

    {/if}

    <!-- Hidden, not destroyed, so unsaved weapon and lock choices survive a tab change. -->
    <div class="build" hidden={tab !== 'build'}>
      <BuildPanel {name} />
      <WeaponProficiency {name} />
    </div>

  {:else if !error}
    <p class="loading">Loading…</p>
  {/if}
</main>

{#if section === 'report'}
  <BattleReport {name} onClose={() => location.replace(`${here}/overview`)} />
{/if}

<style>
  main { max-width: var(--page); margin: 0 auto; padding: 1.25rem 2rem 5rem; }
  .back { display: inline-block; margin-bottom: 1rem; color: var(--text2); font-size: 0.86rem; text-decoration: none; }
  .back:hover { color: var(--text); }
  .loading { color: var(--text2); }

  .tabs { display: flex; gap: 1.5rem; margin: 1.75rem 0 1.25rem; border-bottom: 1px solid var(--border); }
  .tabs a { padding: 0.5rem 0; margin-bottom: -1px; color: var(--text2); font-size: 0.95rem; font-weight: 500;
            text-decoration: none; border-bottom: 2px solid transparent; }
  .tabs a:hover  { color: var(--text); }
  .tabs a.active { color: var(--text); border-bottom-color: var(--gold); }

  .nothing { padding: 2.5rem 0; text-align: center; color: var(--text2); }
  .nothing p { margin: 0 0 0.4rem; }
  .nothing a { color: var(--gold); }

  figure { margin: 1.75rem 0 0; }
  figcaption { margin-bottom: 0.5rem; color: var(--text2); font-size: 0.86rem; }
  figure img { display: block; width: 100%; border-radius: 10px; }

  .build { display: grid; gap: 1.25rem; justify-items: start; }
  .build[hidden] { display: none; }

  /* ── Step cards ───────────────────────────────────────────────────────── */
  .steps { display: flex; flex-direction: column; gap: 0.5rem; }

  .step-card { background: var(--surface); border: 1px solid var(--border);
               border-left: 3px solid var(--border); border-radius: 8px;
               padding: 0.7rem 1rem; transition: border-left-color 0.2s; }
  .step-card.status-done    { border-left-color: var(--green); }
  .step-card.status-running { border-left-color: var(--blue); }
  .step-card.status-failed  { border-left-color: var(--red); }
  .step-card.has-panel      { border-color: var(--border2); }

  .step-header { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 0.8rem; }
  .step-name { flex: 1 1 14rem; font-size: 0.95rem; font-weight: 600; color: var(--text); line-height: 1.35; }
  .about { display: block; font-size: 0.8rem; font-weight: 400; color: var(--text2); }
  .optional { margin-left: 0.5rem; font-size: 0.74rem; font-weight: 400; color: var(--text3); }
  .step-dur  { font-size: 0.72rem; color: var(--text3); font-variant-numeric: tabular-nums; }
  .step-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; }

  /* ── Buttons ──────────────────────────────────────────────────────────── */
  .btn { border: none; border-radius: 6px; padding: 0.35rem 0.8rem; font-size: 0.82rem;
         cursor: pointer; font-weight: 500; transition: background 0.15s, opacity 0.15s; }
  .btn-run      { background: var(--gold); color: var(--on-gold); }
  .btn-run:hover { background: var(--gold-h); }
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
  .log-body { background: #0c0b0a; color: var(--text2); padding: 0.85rem 1rem; margin: 0;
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

  .error { color: var(--red); font-size: 0.85rem; background: rgba(239,68,68,0.1);
           border: 1px solid rgba(239,68,68,0.25); border-radius: 5px; padding: 0.5rem 0.75rem; }
</style>
