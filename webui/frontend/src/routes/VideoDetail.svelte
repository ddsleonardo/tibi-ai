<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { api, type VideoRecord, type TaskSnapshot, type WebUiInputNeeded, type Region } from '../lib/api'
  import StatusBadge from '../lib/StatusBadge.svelte'
  import CalibrationCanvas from '../lib/CalibrationCanvas.svelte'

  export let name: string
  export let onBack: () => void

  let video: VideoRecord | null = null
  let steps: string[] = []
  let tasks: Record<string, TaskSnapshot> = {}
  let activeLog: string | null = null   // step with log panel open
  let error = ''
  let timer: ReturnType<typeof setInterval>

  // Inline calibration canvas
  let showCalibrationCanvas = false
  let calDetecting = false
  let calFrameW = 0
  let calFrameH = 0
  let calRegions: { local_chat: Region; server_log: Region } | null = null

  // Calibration result viewer
  let showCalibrationResult = false
  let calibrationData: Record<string, unknown> | null = null

  async function loadCalibrationData() {
    try { calibrationData = await api.calibration(name) } catch {}
  }

  async function openCalibrationCanvas() {
    calDetecting = true
    error = ''
    try {
      const det = await api.calibrateDetect(name)
      calFrameW   = det.frame_w
      calFrameH   = det.frame_h
      calRegions  = { local_chat: det.regions.local_chat, server_log: det.regions.server_log }
      showCalibrationCanvas = true
    } catch (e: unknown) {
      error = String(e)
    } finally {
      calDetecting = false
    }
  }

  async function confirmCalibration(local_chat: Region, server_log: Region) {
    showCalibrationCanvas = false
    error = ''
    try {
      const { task_id } = await api.calibrateConfirm(name, local_chat, server_log)
      const task = await api.task(task_id)
      tasks = { ...tasks, calibrate: task }
      activeLog = 'calibrate'
    } catch (e: unknown) {
      error = String(e)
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
  const FULLY_AUTO = new Set(['frame_harvest', 'overlap_crops', 'run_ocr', 'loot_summary', 'battle_analysis'])

  // Tag editor
  let tagDraft: { dungeon: string; party: string; level: string; tags: string; notes: string } | null = null
  let tagSaving = false
  let tagSaved = false

  function initTagDraft(v: VideoRecord) {
    tagDraft = {
      dungeon: v.dungeon,
      party:   v.party,
      level:   v.level != null ? String(v.level) : '',
      tags:    v.tags.join(', '),
      notes:   v.notes,
    }
  }

  async function saveTags() {
    if (!tagDraft) return
    tagSaving = true
    try {
      const patch: Record<string, unknown> = {
        dungeon: tagDraft.dungeon,
        party:   tagDraft.party,
        level:   tagDraft.level !== '' ? parseInt(tagDraft.level) : null,
        tags:    tagDraft.tags.split(',').map(t => t.trim()).filter(Boolean),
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
      const updated = await api.task(t.task_id)
      tasks = { ...tasks, [step]: updated }
      checkSentinel(step, tasks[step])
    } catch {}
  }

  function checkSentinel(step: string, task: TaskSnapshot) {
    if (task.returncode !== 2) return
    for (const line of [...task.log].reverse()) {
      if (line.startsWith('{"WEBUI_INPUT_NEEDED"')) {
        try {
          const parsed: WebUiInputNeeded = JSON.parse(line)
          pendingInput = { ...pendingInput, [step]: parsed }
          initFormState(step, parsed)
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

  onMount(() => {
    load()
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
    if (t?.status === 'failed' && t.returncode !== 2) return 'failed'
    return video?.status[step] ?? 'not_started'
  }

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
    <img
      class="thumbnail"
      src="/api/videos/{encodeURIComponent(name)}/thumbnail"
      alt="mid-video frame"
    />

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
        <label class="tags-label">Tags (comma-sep)<input bind:value={tagDraft.tags} /></label>
        <label class="notes-label">Notes<input bind:value={tagDraft.notes} /></label>
        <button class="btn btn-save" on:click={saveTags} disabled={tagSaving}>
          {tagSaved ? '✓ Saved' : tagSaving ? 'Saving…' : 'Save'}
        </button>
      </div>
    {/if}

    <div class="steps">
      {#each steps as step}
        {@const st = stepStatus(step)}
        {@const task = tasks[step]}
        {@const pending = pendingInput[step]}

        <div class="step-card" class:has-panel={pending || (step === 'calibrate' && showCalibrationCanvas)}>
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
                <button class="btn btn-run" on:click={openCalibrationCanvas} disabled={calDetecting}>
                  {calDetecting ? 'Loading…' : 'Calibrate'}
                </button>
              {:else if isRunnable(step)}
                <button class="btn btn-run" on:click={() => runStep(step)}>Run</button>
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

          <!-- Inline calibration canvas -->
          {#if step === 'calibrate' && showCalibrationCanvas && calRegions}
            <div class="panel">
              <CalibrationCanvas
                videoName={name}
                frameW={calFrameW}
                frameH={calFrameH}
                initialRegions={calRegions}
                onConfirm={confirmCalibration}
                onCancel={() => { showCalibrationCanvas = false }}
              />
            </div>
          {/if}

          <!-- Calibration result viewer -->
          {#if step === 'calibrate' && showCalibrationResult}
            <div class="panel cal-result">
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

    {#if video.status['battle_analysis'] === 'done'}
      {@const stem = name.replace(/\.[^.]+$/, '')}
      <div class="report-link">
        <a href="/output/{stem}/battle_analysis/summary.html" target="_blank" rel="noreferrer">
          Open Battle Analysis Report →
        </a>
      </div>
    {/if}
  {:else if !error}
    <p>Loading…</p>
  {/if}
</div>

<style>
  .container { padding: 1.5rem; font-family: sans-serif; max-width: 900px; }
  .back-btn { background: none; border: none; cursor: pointer; color: #2563eb; font-size: 0.9rem; margin-bottom: 0.75rem; padding: 0; }
  h1 { margin: 0.25rem 0 1rem; word-break: break-all; }
  .thumbnail { display: block; max-width: 100%; border-radius: 6px; margin-bottom: 1rem; border: 1px solid #e5e7eb; }
  .tag-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.6rem; margin-bottom: 1.25rem; }
  .tag-form label { display: flex; flex-direction: column; gap: 0.2rem; font-size: 0.75rem; font-weight: 600; color: #374151; }
  .tag-form input, .tag-form select { border: 1px solid #d1d5db; border-radius: 4px; padding: 0.25rem 0.4rem; font-size: 0.85rem; }
  .tags-label input { width: 16rem; }
  .notes-label input { width: 20rem; }
  .btn-save { background: #2563eb; color: #fff; border: none; border-radius: 4px; padding: 0.3rem 0.9rem; font-size: 0.85rem; cursor: pointer; align-self: flex-end; }
  .btn-save:disabled { opacity: 0.7; }

  .steps { display: flex; flex-direction: column; gap: 0.4rem; }
  .step-card { border: 1px solid #e5e7eb; border-radius: 6px; padding: 0.5rem 0.75rem; }
  .step-card.has-panel { border-color: #2563eb; }
  .step-header { display: flex; align-items: center; gap: 0.6rem; }
  .step-name { flex: 1; font-size: 0.9rem; font-weight: 500; }
  .step-dur { font-size: 0.75rem; color: #6b7280; }
  .step-actions { display: flex; gap: 0.4rem; }

  .btn { border: none; border-radius: 4px; padding: 0.2rem 0.6rem; font-size: 0.8rem; cursor: pointer; }
  .btn-run    { background: #2563eb; color: #fff; }
  .btn-cancel { background: #ef4444; color: #fff; }
  .btn-log    { background: #e5e7eb; color: #374151; }
  .btn-disabled { background: #e5e7eb; color: #9ca3af; cursor: default; }

  .panel { margin-top: 0.75rem; border-top: 1px solid #e5e7eb; padding-top: 0.75rem; }
  .panel-info { color: #6b7280; font-size: 0.85rem; margin: 0; }
  .form-panel { display: flex; flex-direction: column; gap: 0.5rem; }
  .form-title { font-weight: 600; font-size: 0.85rem; margin: 0; }
  .radio-row { display: flex; align-items: center; gap: 0.4rem; font-size: 0.85rem; }
  .count { color: #6b7280; }

  .entity-row { display: flex; align-items: center; flex-wrap: wrap; gap: 0.5rem; font-size: 0.85rem; padding: 0.2rem 0; border-bottom: 1px solid #f3f4f6; }
  .entity-name { flex: 0 0 12rem; font-weight: 500; }
  .corrected-input { border: 1px solid #d1d5db; border-radius: 4px; padding: 0.15rem 0.35rem; font-size: 0.8rem; width: 12rem; }

  .form-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 0.5rem; }
  .form-grid label { display: flex; flex-direction: column; gap: 0.2rem; font-size: 0.8rem; }
  .form-grid input, .form-grid select { border: 1px solid #d1d5db; border-radius: 4px; padding: 0.2rem 0.4rem; font-size: 0.85rem; }

  .log-panel { margin-top: 0.25rem; border: 1px solid #d1d5db; border-radius: 6px; overflow: hidden; }
  .log-header { display: flex; align-items: center; gap: 0.75rem; background: #f3f4f6; padding: 0.4rem 0.75rem; font-size: 0.8rem; }
  .log-status { font-weight: bold; }
  .log-cmd { color: #6b7280; font-family: monospace; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .log-body { background: #1e1e1e; color: #d4d4d4; padding: 0.75rem; margin: 0; overflow-x: auto; font-size: 0.75rem; line-height: 1.4; max-height: 400px; overflow-y: auto; white-space: pre-wrap; }

  .btn-view { background: #6b7280; color: #fff; }

  .cal-result { display: flex; flex-direction: column; gap: 0.75rem; }
  .cal-regions { display: flex; gap: 2rem; flex-wrap: wrap; font-size: 0.8rem; }
  .cal-region-name { font-weight: 600; margin: 0 0 0.15rem; text-transform: capitalize; }
  .cal-coords { margin: 0; color: #6b7280; font-family: monospace; }
  .cal-images { display: flex; gap: 1.5rem; flex-wrap: wrap; }
  .cal-image-group { display: flex; flex-direction: column; gap: 0.3rem; }
  .cal-label { margin: 0; font-size: 0.75rem; font-weight: 600; color: #374151; text-transform: capitalize; }
  .cal-image-group img { max-width: 100%; border: 1px solid #e5e7eb; border-radius: 4px; display: block; }

  .report-link { margin-top: 1.25rem; }
  .report-link a { color: #2563eb; font-size: 0.9rem; }
  .error { color: #ef4444; }
</style>
