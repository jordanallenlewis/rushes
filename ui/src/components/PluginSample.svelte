<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { reducedMotion } from '../lib/motion';
  import type { Plugin } from '../lib/types';
  import Icon from './Icon.svelte';

  let { plugin }: { plugin: Plugin } = $props();
  let before = $state(false);
  let paused = $state(reducedMotion());
  let muted = $state(true);
  let movie = $state<HTMLVideoElement>();
  let failed = $state(false);
  const shown = $derived(before ? 'before' : plugin.id);
  const description = $derived(before ? 'The original shot without the drawing.' : plugin.description);

  function toggle() {
    if (!movie) { paused = false; return; }
    if (movie.paused) void movie.play().catch(() => { paused = true; });
    else movie.pause();
  }
</script>

<div class="sample">
  <div class="picture">
    {#if plugin.sample}
      <img src={app.client.pluginSample(shown, 'webp')} alt={description} />
      {#if !failed && (!paused || movie)}
        <video bind:this={movie} src={app.client.pluginSample(shown, 'webm')} loop playsinline {muted} autoplay={!paused}
          onplay={() => paused = false} onpause={() => paused = true} onerror={() => failed = true} aria-hidden="true"></video>
      {/if}
    {:else}
      <p>Example unavailable</p>
    {/if}
  </div>
  {#if plugin.sample}
    {#if plugin.sample_version && plugin.sample_version !== plugin.version}
      <p class="muted">Example made with {plugin.name} {plugin.sample_version}.</p>
    {/if}
    <div class="controls">
      {#if !failed}
        <button class="btn sm ghost icon" aria-label="{paused ? 'Play' : 'Pause'} the {plugin.name} example" onclick={toggle}><Icon name={paused ? 'play' : 'pause'} size={14} /></button>
        <button class="btn sm ghost icon" aria-label="Sound for the {plugin.name} example" aria-pressed={!muted} onclick={() => muted = !muted}><Icon name={muted ? 'sound-off' : 'sound'} size={14} /></button>
      {/if}
      <button class="btn sm ghost compare" aria-pressed={before} onclick={() => before = !before}>{before ? 'With plugin' : 'Without plugin'}</button>
    </div>
  {/if}
</div>

<style>
  .picture { position: relative; display: grid; place-items: center; aspect-ratio: 16 / 9; overflow: hidden; border-radius: var(--r-md); background: var(--c-raised); }
  img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  .controls { display: flex; align-items: center; gap: var(--s-1); margin-top: var(--s-2); }
  .compare { margin-left: auto; }
  p, .controls .btn { color: var(--c-muted); font-size: var(--fs-sm); }
  .controls .btn:hover, .controls .btn[aria-pressed=true] { color: var(--c-text); }
</style>
