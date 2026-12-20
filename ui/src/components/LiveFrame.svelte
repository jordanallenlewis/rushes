<script lang="ts">
  import Icon from './Icon.svelte';
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { fmtTime, headline } from '../lib/runModel';
  import type { KeptFrame } from '../lib/frameStrip';

  // `pinned`: a rendered frame the user scrubbed to (#22); null follows the live frame.
  let { s, pinned = null, pinnedStage = null }: { s: Session; pinned?: KeptFrame | null; pinnedStage?: string | null } = $props();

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
  {#if shown}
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
        {@const fe = s.run.failed ? s.run.stages[s.run.failed]?.error : null}
        {@const err = fe ?? s.run.endError}
        <p class="h">{s.run.ok ? 'Finished' : `Stopped${s.run.failed ? ` at ${s.run.failed}` : ''}`}</p>
        {#if s.run.ok}
          <button class="btn primary" onclick={() => app.go({ view: 'outputs' })}><Icon name="play" />Watch the video</button>
        {:else if err}
          <p class="sub err">{err.message}</p>
          {#if err.fix}<p class="sub">Fix: <code class="mono">{err.fix}</code></p>{/if}
        {:else}
          <p class="sub">See the stage marked red above.</p>
        {/if}
      {:else}
        <p class="h">Nothing running</p>
        <p class="sub">Start a run to watch it here.</p>
      {/if}
    </div>
  {/if}
</figure>

<style>
  .frame { position: relative; margin: 0; border-radius: var(--r-xl); overflow: hidden; background: var(--c-bg); border: 1px solid var(--c-line); box-shadow: var(--e-3); aspect-ratio: 16 / 9; width: 100%; max-height: 100%; }
  img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; outline: none; }
  .chips { position: absolute; left: 0; right: 0; bottom: 0; padding: 28px 14px 12px; display: flex; gap: 8px; background: linear-gradient(to top, color-mix(in srgb, var(--c-bg) 78%, transparent), transparent); pointer-events: none; }
  /* Small frames: the chips go top-right, clear of the burned timecode (top-left) and every caption line (bottom). */
  @media (max-width: 600px) {
    .chips { inset: 8px 8px auto auto; left: auto; padding: 0; background: none; }
    .cap { bottom: 6%; }
  }
  .chips .chip { background: color-mix(in srgb, var(--c-bg) 84%, transparent); backdrop-filter: blur(8px); border-color: var(--c-line-strong); color: var(--c-text); }
  .watch { background: color-mix(in srgb, var(--c-bg) 84%, transparent); border-color: var(--c-line-strong); backdrop-filter: blur(8px); position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); min-height: 48px; }
  .live i { width: 7px; height: 7px; border-radius: 50%; background: var(--c-faint); }
  .pin i { width: 7px; height: 7px; border-radius: 2px; background: var(--c-text); }
  .live.on i { background: var(--c-running); box-shadow: 0 0 8px var(--c-running); animation: pulse 1.6s ease-in-out infinite; }
  .cap { position: absolute; left: 50%; bottom: max(6%, 56px); transform: translateX(-50%); width: max-content; max-width: 90%; text-align: center; font-weight: 650; font-size: clamp(16px, 2.1vw, 30px); line-height: 1.25; text-shadow: var(--e-2); }
  .cap span { transition: color var(--m-base) var(--m-ease); }
  .cap .later { color: var(--c-faint); }
  .cap .said, .cap .now { color: var(--c-text); }
  .wait { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; text-align: center; padding: 24px; }
  .h { font-size: var(--fs-xl); font-weight: 600; }
  .sub { color: var(--c-muted); }
  .spinner { width: 28px; height: 28px; border-radius: 50%; border: 3px solid var(--c-hover); border-top-color: var(--c-running); animation: spin 0.9s linear infinite; margin-bottom: 4px; }
  .err { color: var(--c-danger); }
  code { background: var(--c-raised); padding: 2px 6px; border-radius: 6px; font-size: var(--fs-sm); color: var(--c-text); user-select: all; }
</style>
