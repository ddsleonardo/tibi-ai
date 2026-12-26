<script lang="ts">
  import { api } from './api'

  export let name: string
  export let frame: number
  export let max = Infinity
  /** What the up and down keys step through: "hit", "skip"… */
  export let item: string
  export let onItem: (dir: 1 | -1) => void
  export let onClose: () => void

  let zoom = false   // 1:1 pixels instead of fit to screen

  const step = (delta: number) => (frame = Math.max(0, Math.min(frame + delta, max)))

  function onKey(e: KeyboardEvent) {
    switch (e.key) {
      case 'Escape':     onClose(); break
      case 'ArrowLeft':  e.preventDefault(); step(e.shiftKey ? -10 : -1); break
      case 'ArrowRight': e.preventDefault(); step(e.shiftKey ? 10 : 1); break
      case 'ArrowUp':    e.preventDefault(); onItem(-1); break
      case 'ArrowDown':  e.preventDefault(); onItem(1); break
    }
  }
</script>

<svelte:window on:keydown={onKey} />

<div class="lightbox">
  <button class="lb-backdrop" aria-label="Close" on:click={onClose}></button>
  <button class="lb-close" title="Close (Esc)" on:click={onClose}>✕</button>
  <button class="lb-imgbtn" class:zoomed={zoom} on:click={() => (zoom = !zoom)}
          title={zoom ? 'Fit to screen' : 'View 1:1'}>
    <img class="lb-img" class:zoom src={api.frameUrl(name, frame)} alt="frame {frame}" />
  </button>
  <div class="lb-nav">
    <button title="Previous {item} (↑)" on:click={() => onItem(-1)}>⏮</button>
    <button title="Previous frame (←, Shift = −10)" on:click={() => step(-1)}>‹</button>
    <span class="lb-cap">frame {frame}{' '}<slot /></span>
    <button title="Next frame (→, Shift = +10)" on:click={() => step(1)}>›</button>
    <button title="Next {item} (↓)" on:click={() => onItem(1)}>⏭</button>
    <slot name="actions" />
  </div>
</div>

<style>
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
  .lb-nav :global(button) { background: rgba(255, 255, 255, 0.12); border: none; color: #fff;
    border-radius: 5px; cursor: pointer; font-size: 1.05rem; padding: 0 0.55rem; line-height: 1.7; }
  .lb-nav :global(button):hover { background: rgba(255, 255, 255, 0.24); }
  .lb-cap { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>
