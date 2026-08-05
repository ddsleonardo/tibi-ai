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
      const r = await api.creatureHealing(video)
      data = r
      if (!r.ready) error = r.reason ?? 'No healing data.'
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
  title="Creature healing"
  {rows} {loading} {error}
  tone="heal"
  emptyText="No creature healed itself in this hunt."
  eventNoun="heals"
  eventLabel="Heal"
  totalNoun="hp undone"
  totalLabel="total hp"
  note="Hitpoints restored per self-heal. One box per creature."
  ariaLabel="Hitpoints healed per self-heal, per creature"
/>
