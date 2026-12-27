<script lang="ts">
  // One moment of the recording, over the player: what a pulled edge or a left-out part shows, before anything is made
  // again. The server's still (whole seconds) is there first; the exact frame follows where the browser plays the file.
  let { src, still, at, label }: { src: string; still: string; at: number; label: string } = $props();
  let exact = $state(false);
  let loaded = $state(false); // until a picture is there, the player keeps showing what it had
  let video = $state<HTMLVideoElement | null>(null);
  $effect(() => {
    if (!video) return;
    exact = false;
    video.currentTime = at;
  });
</script>

<div class="rec" class:there={loaded || exact} data-testid="source-picture" data-at={at.toFixed(2)}>
  {#key still}<img src={still} alt="" onload={() => (loaded = true)} onerror={(e) => ((e.currentTarget as HTMLElement).style.visibility = 'hidden')} />{/key}
  <!-- svelte-ignore a11y_media_has_caption -->
  <video bind:this={video} {src} class:exact muted playsinline preload="metadata" aria-hidden="true" onseeked={() => (exact = true)}></video>
  <span class="chip">{label}</span>
</div>

<style>
  .rec { position: absolute; inset: 0; background: var(--c-media-bg); pointer-events: none; }
  .rec:not(.there) { opacity: 0; }
  img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  video:not(.exact) { visibility: hidden; }
  .chip { position: absolute; left: var(--s-4); bottom: var(--s-4); background: var(--c-media-scrim); color: var(--c-on-media); }
</style>
