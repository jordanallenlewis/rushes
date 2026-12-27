<script lang="ts">
  // A file player. The live edit and storyboard drive the same Transport from their own clocks.
  import { onMount } from 'svelte';
  import FirstPicture from './FirstPicture.svelte';
  import Icon from './Icon.svelte';
  import Transport from './Transport.svelte';

  let { src, label, poster, command, first = false, start = 0, end, autoplay = false, muted = $bindable(false),
    duration = $bindable(0), onsize, onerror, testid, master = false }: {
    src: string; label: string; poster?: string; command?: string; first?: boolean;
    start?: number; end?: number; autoplay?: boolean; muted?: boolean; duration?: number;
    onsize?: (w: number, h: number) => void; onerror?: () => void; testid?: string; master?: boolean;
  } = $props();
  let video: HTMLVideoElement;
  let player: HTMLDivElement;
  // A preview with an end is an excerpt. Its slider covers only that excerpt.
  const offset = $derived(end === undefined ? 0 : start);
  const length = $derived(end === undefined ? duration : Math.max(0, Math.min(end, duration || end) - start));
  let time = $state(0);
  let playing = $state(false);
  let untouched = $state(true);
  onMount(() => {
    if (autoplay) {
      if (start) seek(start);
      void video.play().catch(() => {});
    }
  });
  export function toggle() {
    if (video.paused) void video.play().catch(() => {});
    else video.pause();
  }
  function seek(t: number) {
    time = video.currentTime = t;
    untouched = false;
  }
  function opened() {
    duration = Number.isFinite(video.duration) ? video.duration : 0;
    onsize?.(video.videoWidth, video.videoHeight);
    if (start) seek(start);
  }
  function progress() {
    time = video.currentTime;
    if (end !== undefined && time >= end) { video.pause(); seek(start); }
  }
</script>

<div class="player" bind:this={player}>
  <div class="stage">
    <!-- svelte-ignore a11y_media_has_caption -->
    <video bind:this={video} class:master {src} {poster} aria-label={label} data-testid={testid} {muted} playsinline preload="metadata"
      onclick={toggle} onloadedmetadata={opened} ontimeupdate={progress} onplay={() => { playing = true; untouched = false; }} onpause={() => (playing = false)} {onerror}></video>
    {#if first}<FirstPicture {src} shown={untouched} />{/if}
  </div>
  <Transport {playing} time={Math.max(0, time - offset)} duration={length} {command} ontoggle={toggle} onseek={t => seek(t + offset)}>
    <button type="button" class="btn icon ghost" aria-label={muted ? 'Turn the sound on' : 'Turn the sound off'} aria-pressed={muted} onclick={() => (muted = !muted)}><Icon name={muted ? 'sound-off' : 'sound'} /></button>
    <button type="button" class="btn icon ghost" aria-label="Full screen" onclick={() => document.fullscreenElement === player ? document.exitFullscreen() : player.requestFullscreen?.()}><Icon name="expand" /></button>
  </Transport>
</div>

<style>
  .player { display: flex; flex-direction: column; flex: 1; min-height: 0; min-width: 0; width: 100%; container-type: inline-size; }
  .stage { position: relative; flex: 1; width: 100%; min-height: 0; aspect-ratio: 16 / 9; background: var(--c-media-bg); }
  video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  @container (max-width: 360px) { .player :global(.tc) { display: none; } }
</style>
