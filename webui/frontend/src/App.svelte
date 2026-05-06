<script lang="ts">
  import VideoList from './routes/VideoList.svelte'
  import VideoDetail from './routes/VideoDetail.svelte'
  import TaskManager from './lib/TaskManager.svelte'

  let selected: string | null = null
</script>

{#if selected}
  <VideoDetail name={selected} onBack={() => (selected = null)} />
{:else}
  <VideoList onSelect={(name) => (selected = name)} />
{/if}

<TaskManager />
