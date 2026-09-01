<script lang="ts">
  import type { Region } from './api'

  export let videoName: string
  export let frameW: number
  export let frameH: number
  export let initialRegions: { local_chat: Region; server_log: Region }
  export let onConfirm: (local_chat: Region, server_log: Region) => void
  export let onCancel: () => void

  // Handle positions in original frame coordinates
  let lx   = initialRegions.local_chat.x
  let lsep  = initialRegions.local_chat.x + initialRegions.local_chat.w
  let rsep  = initialRegions.server_log.x
  let rx    = initialRegions.server_log.x + initialRegions.server_log.w
  let ty    = initialRegions.local_chat.y
  let by    = initialRegions.local_chat.y + initialRegions.local_chat.h

  let imgEl: HTMLImageElement
  let canvasEl: HTMLCanvasElement
  let wrapEl: HTMLDivElement
  let scale = 0
  let imgH = 0

  function onLoad() {
    scale = imgEl.clientWidth / frameW
    imgH  = imgEl.clientHeight
    render()
  }

  function render() {
    if (!canvasEl || !imgEl || scale === 0) return
    const iw = imgEl.clientWidth, ih = imgEl.clientHeight
    canvasEl.width = iw; canvasEl.height = ih
    const ctx = canvasEl.getContext('2d')!
    const s = scale
    ctx.clearRect(0, 0, iw, ih)

    // Local Chat — blue
    ctx.fillStyle   = 'rgba(0,140,255,0.18)'
    ctx.fillRect(lx*s, ty*s, (lsep-lx)*s, (by-ty)*s)
    ctx.strokeStyle = 'rgba(80,180,255,0.9)'; ctx.lineWidth = 2
    ctx.strokeRect(lx*s, ty*s, (lsep-lx)*s, (by-ty)*s)
    ctx.fillStyle   = 'rgba(80,180,255,0.95)'; ctx.font = 'bold 12px sans-serif'
    ctx.fillText('Local Chat', lx*s + 5, ty*s + 15)

    // Gap overlay
    ctx.fillStyle = 'rgba(0,0,0,0.35)'
    ctx.fillRect(lsep*s, ty*s, (rsep-lsep)*s, (by-ty)*s)

    // Server Log — green
    ctx.fillStyle   = 'rgba(0,210,80,0.14)'
    ctx.fillRect(rsep*s, ty*s, (rx-rsep)*s, (by-ty)*s)
    ctx.strokeStyle = 'rgba(80,240,130,0.9)'; ctx.lineWidth = 2
    ctx.strokeRect(rsep*s, ty*s, (rx-rsep)*s, (by-ty)*s)
    ctx.fillStyle   = 'rgba(80,240,130,0.95)'
    ctx.fillText('Server Log', rsep*s + 5, ty*s + 15)
  }

  // Re-render whenever any handle moves
  $: { lx; lsep; rsep; rx; ty; by; scale; render() }

  type Handle = 'lx' | 'lsep' | 'rsep' | 'rx' | 'ty' | 'by'

  function startDrag(handle: Handle, e: MouseEvent) {
    e.preventDefault()
    const rect = wrapEl.getBoundingClientRect()
    const s    = scale
    const move = (ev: MouseEvent) => {
      const ox = (ev.clientX - rect.left) / s
      const oy = (ev.clientY - rect.top)  / s
      if      (handle === 'lx')   lx   = Math.max(0,        Math.min(ox, lsep - 20))
      else if (handle === 'lsep') lsep = Math.max(lx   + 20, Math.min(ox, rsep - 5))
      else if (handle === 'rsep') rsep = Math.max(lsep + 5,  Math.min(ox, rx   - 20))
      else if (handle === 'rx')   rx   = Math.max(rsep + 20, Math.min(ox, frameW))
      else if (handle === 'ty')   ty   = Math.max(0,         Math.min(oy, by   - 20))
      else if (handle === 'by')   by   = Math.max(ty   + 20, Math.min(oy, frameH))
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup',   up)
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup',   up)
  }

  function confirm() {
    onConfirm(
      { x: Math.round(lx),   y: Math.round(ty), w: Math.round(lsep - lx),  h: Math.round(by - ty) },
      { x: Math.round(rsep), y: Math.round(ty), w: Math.round(rx  - rsep), h: Math.round(by - ty) },
    )
  }
</script>

<div class="cal-wrap">
  <div bind:this={wrapEl} class="frame-wrap">
    <img
      bind:this={imgEl}
      src="/api/videos/{encodeURIComponent(videoName)}/thumbnail"
      alt="video frame"
      draggable="false"
      on:load={onLoad}
    />
    {#if scale > 0}
      <canvas bind:this={canvasEl} class="overlay"></canvas>
      <!-- Vertical handles -->
      <div class="handle v-handle lc-handle" style="left:{lx*scale - 2}px; height:{imgH}px;"
           title="Local Chat left edge"  on:mousedown={e => startDrag('lx',   e)}></div>
      <div class="handle v-handle lc-handle" style="left:{lsep*scale}px;     height:{imgH}px;"
           title="Local Chat right edge" on:mousedown={e => startDrag('lsep', e)}></div>
      <div class="handle v-handle sl-handle" style="left:{rsep*scale - 2}px; height:{imgH}px;"
           title="Server Log left edge"  on:mousedown={e => startDrag('rsep', e)}></div>
      <div class="handle v-handle sl-handle" style="left:{rx*scale}px;       height:{imgH}px;"
           title="Server Log right edge" on:mousedown={e => startDrag('rx',   e)}></div>
      <!-- Horizontal handles -->
      <div class="handle h-handle" style="top:{ty*scale - 2}px; width:100%;"
           title="Top edge"    on:mousedown={e => startDrag('ty', e)}></div>
      <div class="handle h-handle" style="top:{by*scale}px;     width:100%;"
           title="Bottom edge" on:mousedown={e => startDrag('by', e)}></div>
    {/if}
  </div>

  <div class="footer">
    <p class="legend">
      <span class="lc">■ Local Chat</span> &nbsp;
      <span class="sl">■ Server Log</span> &nbsp;
      — drag the coloured lines to adjust
    </p>
    <div class="btns">
      <button class="btn-cancel" on:click={onCancel}>Cancel</button>
      <button class="btn-confirm" on:click={confirm}>Confirm regions</button>
    </div>
  </div>
</div>

<style>
  .cal-wrap   { display: flex; flex-direction: column; gap: 0.5rem;
                background: #111; border-radius: 6px; padding: 0.5rem; }
  .frame-wrap { position: relative; display: inline-block; user-select: none; line-height: 0; }
  .frame-wrap img { display: block; max-width: 100%; cursor: crosshair; }
  .overlay    { position: absolute; top: 0; left: 0; width: 100%; height: 100%;
                pointer-events: none; }

  .handle     { position: absolute; z-index: 10; }
  .v-handle   { width: 4px; cursor: ew-resize; top: 0; }
  .h-handle   { height: 4px; cursor: ns-resize; left: 0; }
  .lc-handle  { background: rgba(80,180,255,0.9); }
  .sl-handle  { background: rgba(80,240,130,0.9); }
  .handle:hover { filter: brightness(1.6); }

  .footer  { display: flex; align-items: center; justify-content: space-between;
              flex-wrap: wrap; gap: 0.5rem; padding: 0 0.25rem; }
  .legend  { font-size: 0.78rem; margin: 0; color: #ccc; font-family: sans-serif; }
  .lc      { color: #50b4ff; }
  .sl      { color: #50f082; }
  .btns    { display: flex; gap: 0.5rem; }
  .btn-confirm { background: #16a34a; color: #fff; border: none; border-radius: 4px;
                  padding: 0.3rem 1rem; font-size: 0.82rem; cursor: pointer; }
  .btn-confirm:hover { background: #15803d; }
  .btn-cancel  { background: #4b5563; color: #fff; border: none; border-radius: 4px;
                  padding: 0.3rem 0.8rem; font-size: 0.82rem; cursor: pointer; }
  .btn-cancel:hover { background: #374151; }
</style>
