<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { playInView } from '../lib/playInView';
  import { onDestroy } from 'svelte';
  import { Playback } from './PluginPlayback.svelte';
  import Icon from './Icon.svelte';

  let { plugin, group }: {
    plugin: { id: string; name: string; description?: string }; group?: Playback;
  } = $props();
  const local = new Playback();
  const playback = $derived(group ?? local);
  const playing = $derived(playback.running.has(plugin.id));
  onDestroy(() => playback.running.delete(plugin.id));
  let failed = $state(false);
  const poster = $derived(app.client.pluginSample(plugin.id, 'webp'));
  const description = $derived(plugin.description ?? `A sample drawn by ${plugin.name}`);
</script>

<div class="picture">
  {#if failed}
    <img src={poster} alt={description} />
  {:else}
    <video muted loop playsinline preload="none" use:playInView={playback.requested}
      src={app.client.pluginSample(plugin.id, 'webm')} {poster} aria-label={description}
      onplaying={() => playback.running.add(plugin.id)} onpause={() => playback.running.delete(plugin.id)}
      onerror={() => { failed = true; playback.running.delete(plugin.id); }}></video>
    {#if !group}
      <button aria-label="{playing ? 'Pause' : 'Play'} the {plugin.name} example" onclick={() => playback.requested = !playing}>
        <Icon name={playing ? 'pause' : 'play'} size={15} />
      </button>
    {/if}
  {/if}
</div>

<style>
  .picture { position: relative; aspect-ratio: 16 / 9; overflow: hidden; background: var(--c-raised); }
  img, video { display: block; width: 100%; height: 100%; }
  button {
    position: absolute; bottom: var(--s-3); left: var(--s-3); display: grid; place-items: center;
    width: var(--h-md); height: var(--h-md); color: var(--c-on-media); background: var(--c-media-scrim); border: 0; border-radius: 50%;
  }
  button:hover { background: var(--c-bg); color: var(--c-text); }
  @media (pointer: coarse) { button { height: var(--h-touch); width: var(--h-touch); } }
</style>
