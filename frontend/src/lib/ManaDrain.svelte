<script lang="ts">
  import { api, type CreatureBoxData } from './api'
  import CreatureBoxPlot from './CreatureBoxPlot.svelte'

  export let name: string

  let data: CreatureBoxData | null = null
  let loading = true
  let error = ''
  let loadedKey = ''

  async function load(video: string) {
    loading = true
    error = ''
    try {
      const r = await api.manaDrain(video)
      data = r
      if (!r.ready) error = r.reason ?? 'No mana-drain data.'
    } catch (e) {
      error = e instanceof Error ? e.message : String(e)
    } finally {
      loading = false
    }
  }

  $: if (name !== loadedKey) {
    loadedKey = name
    load(name)
  }

  $: rows = data?.rows ?? []
</script>

<CreatureBoxPlot
  title="Mana drain"
  {rows} {loading} {error}
  tone="drain"
  emptyText="No creature drained mana in this hunt."
  eventNoun="drains"
  eventLabel="Drain"
  totalNoun="mana lost"
  totalLabel="total mana"
  note="Mana lost per drain hit. One box per creature and player, coloured by player."
  ariaLabel="Mana drained per hit, per creature"
/>
