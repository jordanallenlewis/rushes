<script lang="ts">
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import type { KeptFrame } from '../lib/frameStrip';

  // `pinned`: a rendered frame the user scrubbed to (#22); null follows the live frame.
  // `master`: the run folder has the finished video (out/master.mp4).
  let { s, pinned = null, master = false }: { s: Session; pinned?: KeptFrame | null; master?: boolean } = $props();

  // The stage whose frame to show: the running one if it has a frame, else the latest that had one.
  const latest = $derived.by(() => {
    const r = s.run;
    const cur = r.current ? r.stages[r.current] : null;
    if (cur?.frame) return cur;
    let best = null;
    for (const n of r.order) {
      const st = r.stages[n];
      if (st.frame && (!best || st.frame.seq > best.frame!.seq)) best = st;
    }
    return best;
  });
  const lastImage = $derived([...s.run.previews].reverse().find((p) => p.kind === 'image') ?? null);
  const wanted = $derived(
    pinned
      ? pinned.src
      : latest?.frame
      ? app.client.live(s.take, s.profile, latest.name, latest.frame.seq)
      : lastImage
        ? app.client.preview(s.take, s.profile, lastImage.path)
        : null,
  );

  // Preload, then swap, so the picture never flashes empty between frames.
  let shown = $state<string | null>(null);
  const source = $derived(s.sources?.find(x => x.role === 'main') ?? s.sources?.find(x => x.role !== 'audio'));
  const poster = $derived(source && app.caps.source_media ? app.client.poster(s.take, source.file) : null);
  let failedPoster = $state('');
  // a phone's frame takes the shape of the picture, not the height that is left
  let shape = $state('16 / 9');
  const sized = (w: number, h: number) => { if (w && h) shape = `${w} / ${h}`; };
  const seen = (e: Event) => { const img = e.currentTarget as HTMLImageElement; sized(img.naturalWidth, img.naturalHeight); };
  $effect(() => {
    const src = wanted;
    if (!src || src === shown) return;
    const img = new Image();
    img.onload = () => { shown = src; };
    img.src = src;
    return () => { img.onload = null; };
  });

  const playMaster = $derived(!pinned && !s.active && s.run.ended && s.run.ok && master);
</script>

<figure class="frame" aria-label="Video preview" style:--shape={shape}>
  {#if playMaster}
    <!-- svelte-ignore a11y_media_has_caption -->
    <video class="master" aria-label="The finished video" src={s.masterUrl} poster={shown ?? poster ?? undefined} controls playsinline preload="metadata" onloadedmetadata={(e) => sized(e.currentTarget.videoWidth, e.currentTarget.videoHeight)}></video>
  {:else if shown}
    <img src={shown} alt={pinned ? 'Selected frame' : 'Latest preview'} onload={seen} />
  {:else if poster && failedPoster !== poster}
    <img src={poster} alt="Source recording" onload={seen} onerror={() => failedPoster = poster ?? ''} />
  {:else if source && app.caps.source_media}
    <video muted playsinline preload="metadata" aria-label="Source recording" src={app.client.source(s.take, source.file) + '#t=0.1'}></video>
  {:else}
    <p>{s.active ? 'Getting your files ready' : s.run.ended ? 'No preview available' : 'Nothing running'}</p>
  {/if}
</figure>

<style>
  .frame { display: grid; place-items: center; position: relative; height: 100%; width: 100%; margin: 0; background: var(--c-media-bg); color: color-mix(in oklch, var(--c-on-media) 76%, var(--c-media-bg)); }
  img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  @media (max-width: 600px) { .frame { height: auto; max-height: 62dvh; aspect-ratio: var(--shape); } }
</style>
