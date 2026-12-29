<script lang="ts">
  // Only display an image repainted here by the engine. Never ask another site for a picture.
  import { hub } from '../lib/hub.svelte';
  let { size = 16 }: { size?: number } = $props();
  const image = $derived(hub.state?.picture);
</script>

<span class="mark" class:big={size > 20} style:width="{size}px" style:height="{size}px" aria-hidden="true">
  {#if image && /^data:image\/(?:jpeg|png|webp);base64,/.test(image)}<img src={image} alt="" />
  {:else}{(hub.state?.maker || hub.label).replace(/^@/, '').slice(0, 1).toUpperCase()}{/if}
</span>

<style>
  .mark { flex: none; overflow: hidden; display: inline-grid; place-items: center; border-radius: 50%; background: var(--c-text); color: var(--c-bg); font-size: var(--fs-micro); line-height: 1; font-weight: 650; user-select: none; }
  .big { font-size: var(--fs-lg); }
  img { width: 100%; height: 100%; object-fit: cover; }
</style>
