<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { videoChoice } from '../lib/agentModel';
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { commands } from '../lib/commands.svelte';
  import { newestFrame, type KeptFrame } from '../lib/frameStrip';
  import { seek } from '../lib/seek.svelte';
  import { headline, withSchedStatus } from '../lib/runModel';
  import type { ComputerNames, RunSummary, RemedyAction } from '../lib/runState';
  import RunPhases from '../components/RunPhases.svelte';
  import LiveFrame from '../components/LiveFrame.svelte';
  import LiveScrub from '../components/LiveScrub.svelte';
  import SourceList from '../components/SourceList.svelte';
  import StatusStrip from '../components/StatusStrip.svelte';
  import ModelNotice from '../components/ModelNotice.svelte';
  import ResultCards from '../components/ResultCards.svelte';
  import VersionHistory from '../components/VersionHistory.svelte';

  let { oncontrol, controlling, s, summary, startRun, master, readOnly = false }: { oncontrol: () => void; controlling: boolean; master: boolean; readOnly?: boolean; s: Session; summary: RunSummary; startRun: (opts?: { from?: string; set?: string[]; retryModel?: boolean }) => Promise<void> } = $props();
  let names = $state<ComputerNames>();
  $effect(() => {
    if (app.caps.workers) void app.client.workers().then((result) => { names = result; }).catch(() => {});
  });
  const r = $derived(withSchedStatus(s.run, s.status?.stages, s.status?.schedule?.deps, s.status?.schedule?.mode));
  const lastTurn = $derived(s.status?.turns?.at(-1) ?? null);
  let selected = $state<string | null>(null);
  let detailsOpen = $state(false);
  const reducedMotion = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  let following = $state(!reducedMotion);
  let pinned = $state<KeptFrame | null>(null);
  let holdStage = $state<string | null>(null);
  let busy = $state(false);

  const runId = $derived(r.run);
  let failureOpen = $state(false);
  $effect(() => {
    void runId;
    following = !reducedMotion;
    failureOpen = false;
    pinned = null;
    holdStage = null;
    selected = null; // an open step stays open: the new run's id comes a moment after its start
  });
  const autoStage = $derived.by(() => {
    if (r.current && s.frames.byStage[r.current]?.length) return r.current;
    let best: string | null = null; let seq = -1;
    for (const name of r.order) { const frame = newestFrame(s.frames.byStage[name] ?? []); if (frame && frame.seq > seq) [best, seq] = [name, frame.seq]; }
    return best ?? r.current ?? [...r.order].reverse().find((name: string) => !!r.stages[name]?.frame) ?? null;
  });
  $effect(() => { const follow = following; untrack(() => (holdStage = follow ? null : (holdStage ?? autoStage))); });
  // Only scrubbing adds a reference. Previewing a question leaves the answer chip in place.
  function scrub(frame: KeptFrame | null) {
    pinned = frame;
    if (frame) s.point = { at: frame.t_out };
  }
  const scrubStage = $derived(!following && holdStage ? holdStage : autoStage);
  const kept = $derived(scrubStage ? (s.frames.byStage[scrubStage] ?? []) : []);
  $effect(() => { const first = reducedMotion && !following && !pinned ? kept[0] : null; if (first) untrack(() => (pinned = first)); });
  $effect(() => {
    if (!app.caps.frame_history) return;
    const names = r.order.filter((name) => name === r.current || !!r.stages[name]?.frame);
    for (const name of names) if (!untrack(() => s.frames.byStage[name])) s.frames.reload(name, true);
  });
  $effect(() => {
    const request = seek.value;
    if (!request) return;
    let best: { stage: string; frame: KeptFrame; distance: number } | null = null;
    for (const [stage, frames] of Object.entries(s.frames.byStage)) {
      for (const frame of frames) {
        const distance = Math.abs(frame.t_out - request.t);
        if (!best || distance < best.distance || (distance === best.distance && frame.seq < best.frame.seq)) best = { stage, frame, distance };
      }
    }
    if (best) {
      holdStage = best.stage;
      following = false;
      pinned = best.frame;
      seek.consume(request.id);
    }
  });

  onMount(() => commands.register([
    { id: 'run.preview', title: 'Play or pause the preview', group: 'Run', keys: 'Space', icon: 'play', hint: 'Preview', aliases: ['follow live', 'freeze'],
      when: () => !document.activeElement?.closest('button, summary, a[href]'), run: () => togglePreview() },
    { id: 'run.live', title: 'Jump to the live frame', group: 'Run', keys: 'L', icon: 'play', aliases: ['follow', 'newest frame'], when: () => !following && kept.length > 0, run: () => { following = true; pinned = null; } },
    { id: 'run.details', title: 'Show or hide run details', group: 'Run', keys: 'G', icon: 'list', hint: 'Details', aliases: ['stages', 'pipeline', 'steps'], run: () => (detailsOpen = !detailsOpen) },
    { id: 'run.sign-off', title: 'Sign off when the run needs you', group: 'Run', keys: 'S', icon: 'check', hint: 'Sign off', when: () => !!summary.needsYou?.group && !readOnly, run: () => void signOff() },
    { id: 'run.rerun-stage', title: 'Re-run the selected stage in Details', group: 'Run', keys: 'R', icon: 'rerun', when: () => detailsOpen && !!selected && !readOnly, run: () => void rerun() },
  ]));

  // The finished video has its own player: one set of controls, not two.
  const playing = $derived(!s.active && s.run.ended && s.run.ok && master && !pinned);
  const neverRan = $derived(!s.active && !r.run && !s.status && (s.conn === 'live' || s.conn === 'norun'));
  let preview = $state<HTMLDivElement>();
  function togglePreview() {
    const video = playing ? preview?.querySelector<HTMLVideoElement>('video.master') : null;
    if (video) return void (video.paused ? video.play() : video.pause());
    if (following) { following = false; pinned = newestFrame(kept); }
    else { following = true; pinned = null; }
  }

  async function remedy(action: RemedyAction) {
    busy = true;
    try {
      await startRun({ from: action.from, set: action.set });
      app.toast('ok', action.label);
    } catch (error) { app.error(error, 'Could not start the fix'); }
    finally { busy = false; }
  }
  async function signOff() {
    const group = summary.needsYou?.group;
    if (!group) return;
    busy = true;
    try {
      s.signoff = await app.client.sign(s.take, s.profile, group, '');
      app.toast('ok', `Signed off the ${group}`);
      await startRun();
    } catch (error) { app.error(error, `Could not sign off the ${group}`); }
    finally { busy = false; }
  }
  // from the first step on: finished steps are skipped when nothing about them changed, also after an update
  const resume = () => startRun();
  async function rerun(stage = selected) {
    if (!stage || busy) return;
    busy = true;
    try { await app.client.rerun(s.take, s.profile, stage); app.toast('ok', `Re-running · ${headline(stage, r.cutMode)}`); await s.refreshRun(); }
    catch (error) { app.error(error, `Could not restart this step`); }
    finally { busy = false; }
  }
</script>

<div class="run-view">
  <div class="top" class:open={!!summary.failure && failureOpen}>
    {#if neverRan}
      <h1>This project has not run yet</h1>
      {#if !readOnly}<p class="next">The picture, the progress and your choices appear here while it runs.</p>{/if}
      {#if s.sources.length}<div class="sources" aria-label="Footage of this project"><SourceList sources={s.sources} /></div>{/if}
    {:else}
      <StatusStrip {oncontrol}
        {master} {readOnly} changed={s.status?.qa_inputs_changed === true} onretry={() => startRun()} oncheck={() => rerun('qa')}
        {summary} run={r} lastSecs={s.lastSecs} detailsOpen={summary.failure ? failureOpen : detailsOpen} busy={busy || controlling}
        allSigned={!!s.signoff?.groups.length && s.signoff.groups.every((group) => group.state === 'signed')}
        ontoggle={() => (failureOpen = !failureOpen)} onremedy={remedy} onsign={signOff} onboard={() => app.go({ view: 'storyboard' })}
        onreview={() => app.go({ view: 'review' })} onoutputs={() => app.go({ view: 'outputs' })} onresume={resume}
      />
    {/if}
    {#if !neverRan}<ModelNotice run={r} status={s.status} live={!!s.active} onrepeat={readOnly ? undefined : () => void startRun({ retryModel: true })} />{/if}
    {#if !neverRan}<RunPhases {names} run={r} lastSecs={s.lastSecs} bind:detailsOpen bind:selected {readOnly} onrerun={rerun} />{/if}
    {#if detailsOpen && !s.active && (lastTurn || (!readOnly && app.caps.versions && s.status?.versions?.length))}
      <details><summary>Outputs and versions</summary>
        {#if lastTurn}<ResultCards turn={lastTurn} take={s.take} profile={s.profile} />{/if}
        {#if !readOnly && app.caps.versions && s.status?.versions?.length}<VersionHistory take={s.take} profile={s.profile} versions={s.status.versions} onreverted={() => void s.refresh()} />{/if}
      </details>
    {/if}
  </div>
  {#if !neverRan}
  {#key r.run}<div class="preview" bind:this={preview}><LiveFrame {s} {master} pinned={following ? null : pinned} /></div>{/key}
  {#if !playing}<LiveScrub live={!!s.active} frames={kept} stage="video" duration={s.duration} peaks={s.peaks} decisions={s.agent.decisions.filter(d => videoChoice(d, r.unneeded))} bind:following bind:pinned={() => pinned, scrub} />{/if}
  {/if}
</div>

<style>
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); }
  .next { margin: var(--s-2) 0 var(--s-5); color: var(--c-muted); }
  .sources { max-width: 44rem; }
  summary { padding: var(--s-3) 0; color: var(--c-muted); cursor: pointer; }
  .run-view { display: grid; grid-template-columns: minmax(0, 1fr); grid-template-rows: auto minmax(0, 1fr) auto; gap: var(--s-5); min-height: 0; flex: 1; container-type: size; }
  .top { min-width: 0; max-height: min(38dvh, 48cqh); overflow: auto; }
  /* it scrolls, so it clips what is outside it: the focus ring of a button at its edge is drawn inside the button */
  .top :global(.btn:focus-visible) { outline-offset: -2px; }
  .top :global(.btn.primary:focus-visible) { outline-offset: -4px; outline-color: var(--c-accent-text); }
  /* what went wrong comes before the picture: it gets the room it needs */
  .top.open { max-height: 72cqh; }
  .preview { min-height: 0; }
  /* a phone: the picture has its own shape and follows the steps; no black block down to the bar */
  @media (max-width: 600px) { .run-view { grid-template-rows: auto auto auto; align-content: start; } }
</style>
