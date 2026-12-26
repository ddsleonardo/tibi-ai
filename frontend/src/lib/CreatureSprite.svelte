<script lang="ts">
  import { sprites, wantSprite } from './sprites'

  export let name: string
  export let size = 32

  let brokenSrc = ''
  $: wantSprite(name)
  $: src = $sprites[name.toLowerCase()]
</script>

<span class="sprite" style="width:{size}px;height:{size}px" title={name}>
  {#if src && src !== brokenSrc}
    <img {src} alt={name} loading="lazy" on:error={() => (brokenSrc = src)} />
  {:else}
    <span class="initial" aria-hidden="true">{name[0]}</span>
  {/if}
</span>

<style>
  .sprite { display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; }
  img { max-width: 100%; max-height: 100%; object-fit: contain; }
  .initial { width: 80%; height: 80%; display: grid; place-items: center; border-radius: 50%;
             background: var(--surface2); color: var(--text3); font-size: 0.7rem; font-weight: 600; }
</style>
