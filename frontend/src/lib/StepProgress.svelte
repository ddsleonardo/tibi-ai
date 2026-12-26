<script lang="ts">
  import { cardOf, isStepDone, requiredSteps, stepLabel } from './steps'

  export let steps: string[]
  export let status: Record<string, string>
  export let running: string | undefined

  $: needed = requiredSteps(steps)
  $: done   = needed.filter((s) => isStepDone(status, s))
  $: next   = needed.find((s) => !isStepDone(status, s))
</script>

<div class="progress">
  <div class="segments" aria-hidden="true">
    {#each needed as s (s)}
      <i class:done={isStepDone(status, s)} class:active={!!running && cardOf(running) === s}></i>
    {/each}
  </div>
  <p>{done.length} of {needed.length} steps{next ? ` · next: ${stepLabel(next)}` : ''}</p>
</div>

<style>
  .progress { flex: 1; min-width: 0; }
  p { margin: 0.35rem 0 0; font-size: 0.76rem; color: var(--text3); }
  .segments { display: flex; gap: 3px; }
  i { flex: 1; height: 4px; border-radius: 2px; background: var(--border); }
  i.done   { background: var(--green-d); }
  i.active { background: var(--blue); }
</style>
