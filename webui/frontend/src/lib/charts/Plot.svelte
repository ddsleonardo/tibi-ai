<script lang="ts">
  import { onMount, onDestroy } from 'svelte'
  import { baseLayout } from './theme'

  export let data: any[] = []
  export let layout: Record<string, any> = {}
  export let height = 360
  // Called with the relayout event data (e.g. for a rangeslider brush).
  export let onRelayout: ((e: any) => void) | null = null

  let el: HTMLDivElement
  let Plotly: any
  let plotted = false
  const config = { responsive: true, displayModeBar: false }

  async function render() {
    if (!el) return
    if (!Plotly) Plotly = (await import('plotly.js-dist-min')).default
    const merged = baseLayout(height, layout)
    if (!plotted) {
      await Plotly.newPlot(el, data, merged, config)
      plotted = true
      if (onRelayout) (el as any).on('plotly_relayout', onRelayout)
    } else {
      await Plotly.react(el, data, merged, config)
    }
  }

  onMount(() => {
    render()
    const ro = new ResizeObserver(() => { if (Plotly && plotted) Plotly.Plots.resize(el) })
    ro.observe(el)
    return () => ro.disconnect()
  })

  onDestroy(() => { if (Plotly && el) Plotly.purge(el) })

  // Re-render when inputs change (after the first plot exists).
  $: if (plotted) { void data; void layout; render() }
</script>

<div bind:this={el} style="width:100%;height:{height}px"></div>
