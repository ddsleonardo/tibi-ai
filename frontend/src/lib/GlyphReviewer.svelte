<script lang="ts">
  import { onMount, onDestroy } from 'svelte'

  export let candidates: { phrase: string; image_url: string }[]
  export let onCommit: (approved: string[]) => void
  export let onCancel: () => void

  type Decision = 'accept' | 'reject' | 'ignore'

  let index = 0
  let decisions: Record<string, Decision> = {}
  let showSummary = false

  $: current = candidates[index]
  $: accepted = Object.values(decisions).filter(d => d === 'accept').length
  $: progress = candidates.length ? (index / candidates.length) * 100 : 0

  function decide(d: Decision) {
    if (!current) return
    decisions = { ...decisions, [current.phrase]: d }
    if (index < candidates.length - 1) {
      index++
    } else {
      showSummary = true
    }
  }

  function goBack() {
    if (index > 0) { index--; showSummary = false }
  }

  function commit() {
    const approved = candidates
      .filter(c => decisions[c.phrase] === 'accept')
      .map(c => c.phrase)
    onCommit(approved)
  }

  function reviewAgain() {
    index = 0
    showSummary = false
  }

  function onKey(e: KeyboardEvent) {
    if (showSummary) return
    if (e.key === 'a' || e.key === 'A' || e.key === 'Enter') { e.preventDefault(); decide('accept') }
    else if (e.key === 'r' || e.key === 'R')                  { e.preventDefault(); decide('reject') }
    else if (e.key === 's' || e.key === 'S' || e.key === ' ') { e.preventDefault(); decide('ignore') }
    else if (e.key === 'ArrowLeft' || e.key === 'Backspace')   { e.preventDefault(); goBack() }
  }

  onMount(() => window.addEventListener('keydown', onKey))
  onDestroy(() => window.removeEventListener('keydown', onKey))
</script>

<div class="reviewer">
  {#if !showSummary && current}
    <!-- Progress bar -->
    <div class="progress-track">
      <div class="progress-fill" style="width:{progress}%"></div>
    </div>
    <p class="counter">{index + 1} / {candidates.length}</p>

    <!-- Glyph display -->
    <div class="glyph-stage">
      <img
        src={current.image_url}
        alt={current.phrase}
        class="glyph-img"
        draggable="false"
      />
      <p class="phrase-text">{current.phrase}</p>
    </div>

    <!-- Buttons -->
    <div class="btn-row">
      <button class="btn btn-back" on:click={goBack} disabled={index === 0} title="Back (←)">←</button>
      <button class="btn btn-accept" on:click={() => decide('accept')} title="Accept (A / Enter)">
        Accept <kbd>A</kbd>
      </button>
      <button class="btn btn-ignore" on:click={() => decide('ignore')} title="Skip (S / Space)">
        Skip <kbd>S</kbd>
      </button>
      <button class="btn btn-reject" on:click={() => decide('reject')} title="Reject (R)">
        Reject <kbd>R</kbd>
      </button>
      <button class="btn btn-cancel" on:click={onCancel}>Cancel</button>
    </div>

    <!-- Decision history strip -->
    {#if index > 0}
      <div class="history">
        {#each candidates.slice(0, index) as c}
          {@const d = decisions[c.phrase]}
          <span class="hist-pip pip-{d ?? 'none'}" title={c.phrase}></span>
        {/each}
      </div>
    {/if}

  {:else if showSummary}
    <div class="summary">
      <p class="summary-title">Review complete</p>
      <p class="summary-count">
        <span class="num-accept">{accepted}</span> accepted &nbsp;·&nbsp;
        <span class="num-other">{candidates.length - accepted}</span> skipped / rejected
      </p>
      <div class="btn-row">
        <button class="btn btn-review" on:click={reviewAgain}>Review again</button>
        <button class="btn btn-commit" on:click={commit} disabled={accepted === 0}>
          Commit {accepted} glyph{accepted !== 1 ? 's' : ''}
        </button>
      </div>
    </div>
  {/if}
</div>

<style>
  .reviewer { display: flex; flex-direction: column; align-items: center; gap: 1rem;
              padding: 1rem 0.5rem; }

  /* Progress */
  .progress-track { width: 100%; height: 3px; background: var(--border); border-radius: 2px; }
  .progress-fill  { height: 100%; background: var(--blue); border-radius: 2px; transition: width 0.15s; }
  .counter        { font-size: 0.75rem; color: var(--text3); margin: 0; }

  /* Glyph stage */
  .glyph-stage { display: flex; flex-direction: column; align-items: center; gap: 0.75rem;
                 background: #000; border: 1px solid var(--border); border-radius: 8px;
                 padding: 1.5rem 2rem; min-width: 280px; }
  .glyph-img   { image-rendering: pixelated; height: 88px; width: auto;
                 display: block; }
  .phrase-text { font-family: 'Cascadia Code', 'Fira Mono', monospace; font-size: 1rem;
                 color: var(--text2); margin: 0; letter-spacing: 0.05em; }

  /* Buttons */
  .btn-row { display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; justify-content: center; }
  .btn     { border: none; border-radius: 5px; padding: 0.35rem 0.85rem; font-size: 0.82rem;
             cursor: pointer; font-weight: 500; transition: background 0.12s; display: flex;
             align-items: center; gap: 0.35rem; }
  .btn:disabled { opacity: 0.4; cursor: default; }

  .btn-accept { background: rgba(34,197,94,0.18); color: #4ade80;
                border: 1px solid rgba(34,197,94,0.35); }
  .btn-accept:hover:not(:disabled) { background: rgba(34,197,94,0.3); }

  .btn-ignore { background: var(--surface2); color: var(--text2); border: 1px solid var(--border); }
  .btn-ignore:hover:not(:disabled) { background: var(--border); }

  .btn-reject { background: rgba(239,68,68,0.15); color: #f87171;
                border: 1px solid rgba(239,68,68,0.3); }
  .btn-reject:hover:not(:disabled) { background: rgba(239,68,68,0.28); }

  .btn-back   { background: var(--surface2); color: var(--text3); border: 1px solid var(--border);
                padding: 0.35rem 0.6rem; }
  .btn-back:hover:not(:disabled) { color: var(--text2); background: var(--border); }

  .btn-cancel { background: none; border: 1px solid var(--border); color: var(--text3);
                font-size: 0.78rem; }
  .btn-cancel:hover { color: var(--text2); }

  kbd { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15);
        border-radius: 3px; padding: 0 0.25rem; font-size: 0.72rem; font-family: monospace; }

  /* Decision history */
  .history  { display: flex; gap: 3px; flex-wrap: wrap; justify-content: center; max-width: 360px; }
  .hist-pip { width: 8px; height: 8px; border-radius: 2px; }
  .pip-accept { background: #4ade80; }
  .pip-reject { background: #f87171; }
  .pip-ignore { background: var(--border2); }
  .pip-none   { background: var(--border); }

  /* Summary */
  .summary       { display: flex; flex-direction: column; align-items: center; gap: 1rem; }
  .summary-title { font-size: 1rem; font-weight: 600; color: var(--text); margin: 0; }
  .summary-count { font-size: 0.9rem; color: var(--text2); margin: 0; }
  .num-accept    { color: #4ade80; font-weight: 600; }
  .num-other     { color: var(--text3); }

  .btn-commit { background: var(--green); color: #fff; padding: 0.4rem 1.2rem; font-size: 0.88rem; }
  .btn-commit:hover:not(:disabled) { background: var(--green-d); }
  .btn-review { background: var(--surface2); color: var(--text2); border: 1px solid var(--border); }
  .btn-review:hover { background: var(--border); }
</style>
