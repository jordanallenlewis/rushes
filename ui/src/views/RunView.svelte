<script lang="ts">
  import type { Snippet } from 'svelte';
  import { onMount, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { commands } from '../lib/commands.svelte';
  import { shell } from '../lib/shell.svelte';
  import { newestFrame, type KeptFrame } from '../lib/frameStrip';
  import { seek } from '../lib/seek.svelte';
  import { withSchedStatus } from '../lib/runModel';
  import type { ComputerNames, RunSummary, RemedyAction } from '../lib/runState';
  import Details from '../components/Details.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import LiveFrame from '../components/LiveFrame.svelte';
  import LiveScrub from '../components/LiveScrub.svelte';
  import SourceList from '../components/SourceList.svelte';
  import StatusStrip from '../components/StatusStrip.svelte';
  import ProgressChecklist from '../components/ProgressChecklist.svelte';
  import ResultCards from '../components/ResultCards.svelte';
  import VersionHistory from '../components/VersionHistory.svelte';

  let { s, summary, startRun, master, readOnly = false, choice }: { choice?: Snippet; master: boolean; readOnly?: boolean; s: Session; summary: RunSummary; startRun: (opts?: { from?: string; set?: string[] }) => Promise<void> } = $props();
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

  const autoStage = $derived.by(() => {
    if (r.current && s.frames.byStage[r.current]?.length) return r.current;
    let best: string | null = null; let seq = -1;
    for (const name of r.order) { const frame = newestFrame(s.frames.byStage[name] ?? []); if (frame && frame.seq > seq) [best, seq] = [name, frame.seq]; }
    return best ?? r.current ?? [...r.order].reverse().find((name: string) => !!r.stages[name]?.frame) ?? null;
  });
  $effect(() => { const follow = following; untrack(() => (holdStage = follow ? null : (holdStage ?? autoStage))); });
  $effect(() => { if (!following && pinned) s.point = { at: pinned.t_out }; });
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
    { id: 'run.preview', title: 'Play or pause the preview', group: 'Run', keys: 'Space', icon: 'play', hint: 'Preview', aliases: ['follow live', 'freeze'], run: () => togglePreview() },
    { id: 'run.live', title: 'Jump to the live frame', group: 'Run', keys: 'L', icon: 'play', aliases: ['follow', 'newest frame'], when: () => !following && kept.length > 0, run: () => { following = true; pinned = null; } },
    { id: 'run.details', title: 'Show or hide run details', group: 'Run', keys: 'G', icon: 'list', hint: 'Details', aliases: ['stages', 'pipeline', 'steps'], run: () => (detailsOpen = !detailsOpen) },
    { id: 'run.sign-off', title: 'Sign off when the run needs you', group: 'Run', keys: 'S', icon: 'check', hint: 'Sign off', when: () => summary.kind === 'needs-you' && !readOnly, run: () => void signOff() },
    { id: 'run.rerun-stage', title: 'Re-run the selected stage in Details', group: 'Run', keys: 'R', icon: 'rerun', when: () => detailsOpen && !!selected && !readOnly, run: () => void rerun() },
  ]));

  function togglePreview() {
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
    if (!group) { shell.setInspector(true); shell.setTab('agent'); return; }
    busy = true;
    try {
      s.signoff = await app.client.sign(s.take, s.profile, group, '');
      app.toast('ok', `Signed off the ${group}`);
      await startRun();
    } catch (error) { app.error(error, `Could not sign off the ${group}`); }
    finally { busy = false; }
  }
  async function rerun() {
    if (!selected) return;
    try { await app.client.rerun(s.take, s.profile, selected); app.toast('ok', `Re-running ${selected}`); await s.refreshRun(); }
    catch (error) { app.error(error, `Could not re-run ${selected}`); }
  }
</script>

{#if !r.run && (s.conn === 'live' || s.conn === 'norun') && !s.status}
  <div class="panel fill"><EmptyState icon="play" title="This take has not run yet"><p>Press <b>Run</b> at the top right. Progress and choices appear here while it works.</p>{#if s.sources.length}<div class="sources" aria-label="Sources of this take"><SourceList sources={s.sources} /></div>{/if}</EmptyState></div>
{@render choice?.()}
{:else}
  <div class="run-view">
    <div class="top">
    <StatusStrip {names}
      {master} {readOnly} changed={s.status?.qa_inputs_changed === true} onretry={() => startRun()}
      {summary} run={r} lastSecs={s.lastSecs} {detailsOpen} {busy}
      allSigned={!!s.signoff?.groups.length && s.signoff.groups.every((group) => group.state === 'signed')}
      ontoggle={() => (detailsOpen = !detailsOpen)} onremedy={remedy} onsign={signOff}
      onreview={() => app.go({ view: 'review' })} onoutputs={() => app.go({ view: 'outputs' })} onresume={() => startRun({ from: summary.stoppedStage ?? undefined })}
    />
    <!-- Details lists every step itself: while it is open, the closed rows make room so the video stays whole -->
    {#if !detailsOpen}<ProgressChecklist run={s.run} />{/if}
    <div hidden={detailsOpen}>{@render choice?.()}</div>
    {#if !s.active && lastTurn}<ResultCards turn={lastTurn} take={s.take} profile={s.profile} />{/if}
    {#if !detailsOpen && !s.active && !readOnly && app.caps.versions && s.status?.versions?.length}<VersionHistory take={s.take} profile={s.profile} versions={s.status.versions} onreverted={() => void s.refresh()} />{/if}
    {#if detailsOpen}<Details {names} {s} run={r} bind:selected {readOnly} onclose={() => (detailsOpen = false)} onrerun={rerun} />{/if}
    </div>
    <div class="preview"><LiveFrame {s} {master} pinned={following ? null : pinned} pinnedStage={scrubStage} /></div>
    <LiveScrub frames={kept} stage={scrubStage ?? 'run'} duration={s.duration} peaks={s.peaks} decisions={s.agent.decisions} bind:following bind:pinned />
  </div>
{/if}

<style>
  .fill { flex: 1; }
  .sources { width: min(440px, 100%); margin: var(--s-6) auto 0; text-align: left; }
  .run-view { display: grid; grid-template-rows: auto minmax(0, 1fr) auto; gap: var(--s-6); min-height: 0; height: 100%; overflow-y: auto; }
  .top { display: grid; min-width: 0; grid-template-columns: minmax(0, 1fr); gap: var(--s-6); }
  /* the largest 16:9 box that fits what is left between the head and the scrubber */
  .preview { min-height: 320px; display: grid; place-items: center; container-type: size; }
  .preview :global(.frame) { width: min(100cqw, calc(100cqh * 16 / 9)); max-height: none; }
  @media (max-width: 1099px) {
    .run-view { height: auto; grid-template-rows: auto auto auto; overflow: visible; }
    .preview { min-height: 0; container-type: normal; }
    .preview :global(.frame) { width: 100%; }
  }
</style>
