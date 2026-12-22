<script lang="ts">
  import Icon from './Icon.svelte';
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { fmtTime, headline } from '../lib/runModel';
  import type { KeptFrame } from '../lib/frameStrip';

  // `pinned`: a rendered frame the user scrubbed to (#22); null follows the live frame.
  // `master`: the run folder has the finished video (out/master.mp4).
  let { s, pinned = null, pinnedStage = null, master = false }: { s: Session; pinned?: KeptFrame | null; pinnedStage?: string | null; master?: boolean } = $props();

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
  let key = $state(0);
  $effect(() => {
    const src = wanted;
    if (!src || src === shown) return;
    const img = new Image();
    img.onload = () => {
      shown = src;
      key++;
    };
    img.src = src;
  });

  // A frame from the render stage on already has its captions burned in; drawing the caption layer over it doubles them.
  const burned = $derived.by(() => {
    const o = s.run.order;
    const from = o.indexOf('render');
    const name = pinned ? pinnedStage ?? latest?.name : latest?.name;
    const at = name ? o.indexOf(name) : -1;
    const shownStage = pinned ? s.run.stages[pinnedStage ?? latest?.name ?? ''] : latest;
    return (from >= 0 && at >= from) || shownStage?.frame?.captioned === true;
  });
  // A finished run: the picture is only its last frame, so it offers the video itself.
  const finished = $derived(!pinned && !s.active && s.run.ended && s.run.ok === true);
  // #354: once it has finished, the picture is the master itself (the last live frame is a low-resolution preview),
  // with that frame as its poster until the video loads; a frame scrubbed to still shows that frame.
  const playMaster = $derived(finished && master);
  const tOut = $derived(pinned ? pinned.t_out : (latest?.frame?.t_out ?? null));
  // Caption words around the frame's output time: the ones already spoken are lit, the current one highlighted.
  const line = $derived.by(() => {
    const w = s.words?.words;
    if (!w?.length || tOut === null) return [];
    let i = w.findIndex((x) => x[1] > tOut);
    if (i < 0) i = w.length - 1;
    const a = Math.max(0, i - 4);
    return w.slice(a, a + 9).map((x, k) => ({ text: x[2], state: x[0] > tOut ? 'later' : a + k === i ? 'now' : 'said' }));
  });
</script>

<figure class="frame" aria-label="Live frame">
  {#if playMaster}
    <!-- svelte-ignore a11y_media_has_caption -->
    <video class="master" aria-label="The finished video" src={app.client.media(s.take, s.profile, 'master')} poster={shown ?? undefined} controls playsinline preload="metadata"></video>
  {:else if shown}
    {#key key}
      <img class="enter" src={shown} alt={latest ? `Live ${latest.name} frame` : 'Latest preview'} />
    {/key}
    <div class="chips">
      {#if pinned}
        <span class="chip pin"><i></i>{pinnedStage ?? latest?.name ?? 'rendered'} · rendered frame</span>
        <span class="chip num">{fmtTime(pinned.t_out, true)}</span>
      {:else if latest}
        {#if s.active && !s.run.ended}<span class="chip live" class:on={s.run.current === latest.name}><i></i>Live · {latest.name}</span>
        {:else if !finished}<span class="chip"><i></i>Last frame rendered</span>{/if}
        {#if tOut !== null && !finished}<span class="chip num">{fmtTime(tOut, true)}</span>{/if}
      {:else if lastImage}
        <span class="chip">{lastImage.stage} preview</span>
      {/if}
    </div>
    {#if finished}
      <button class="watch btn" onclick={() => app.go({ view: 'outputs' })}><Icon name="play" />Watch the video</button>
    {/if}
    {#if line.length && !burned && !finished}
      <figcaption class="cap" aria-hidden="true">
        {#each line as w, i (i)}<span class={w.state}>{w.text}</span>{' '}{/each}
      </figcaption>
    {/if}
  {:else}
    <div class="wait">
      {#if s.run.current}
        <div class="spinner" aria-hidden="true"></div>
        <p class="h">{headline(s.run.current)}</p>
        <p class="sub">The picture appears here when a stage that works on frames starts.</p>
      {:else if s.run.ended}
        <p class="h">{s.run.ok ? 'Finished' : 'No preview available'}</p>
        {#if s.run.ok}
          <button class="btn primary" onclick={() => app.go({ view: 'outputs' })}><Icon name="play" />Watch the video</button>
        {/if}
      {:else if s.active}
        <div class="spinner" aria-hidden="true"></div>
        <p class="h">{s.active.state === 'paused' ? 'Paused' : s.run.order.length ? 'Getting the next step ready' : 'Getting your files ready'}</p>
        <p class="sub">The picture appears here when a stage that works on frames starts.</p>
      {:else}
        <p class="h">Nothing running</p>
        <p class="sub">Start a run to watch it here.</p>
      {/if}
    </div>
  {/if}
</figure>

<style>
  /* the picture: as large as its place allows, 16:9, letterboxed on the window's own background, with no frame */
  .frame { position: relative; margin: 0; border-radius: var(--r-xs); overflow: hidden; background: var(--c-bg); aspect-ratio: 16 / 9; width: 100%; max-height: 100%; }
  img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; outline: none; }
  /* what is over the picture reads the same in both themes: a dark scrim and a light label */
  .chips { position: absolute; left: var(--s-4); bottom: var(--s-4); display: flex; gap: var(--s-3); pointer-events: none; }
  /* Small frames: the chips go top-right, clear of the burned timecode (top-left) and every caption line (bottom). */
  @media (max-width: 600px) {
    .chips { inset: var(--s-4) var(--s-4) auto auto; }
    .cap { bottom: 6%; }
  }
  .chips .chip { height: var(--h-xs); border-color: transparent; background: var(--c-media-scrim); color: var(--c-on-media); }
  .watch { position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); border-color: transparent; background: var(--c-media-scrim); color: var(--c-on-media); }
  .live i { width: 6px; height: 6px; border-radius: 50%; background: var(--c-on-media); opacity: 0.5; }
  .pin i { width: 6px; height: 6px; background: var(--c-on-media); }
  .live.on i { opacity: 1; animation: pulse 1.6s ease-in-out infinite; }
  .cap { position: absolute; left: 50%; bottom: max(6%, 56px); transform: translateX(-50%); width: max-content; max-width: 90%; text-align: center; font-weight: 650; font-size: clamp(16px, 2.1vw, 30px); line-height: 1.25; text-shadow: var(--e-pop); }
  .cap span { transition: color var(--m-base) var(--ease); }
  .cap .later { color: var(--c-on-media); opacity: 0.45; }
  .cap .said, .cap .now { color: var(--c-on-media); }
  .wait { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; text-align: center; padding: 24px; }
  .h { font-size: var(--fs-xl); font-weight: 600; }
  .sub { color: var(--c-muted); }
  .spinner { width: 28px; height: 28px; border-radius: 50%; border: 3px solid var(--c-hover); border-top-color: var(--c-text); animation: spin 0.9s linear infinite; margin-bottom: 4px; }
</style>
