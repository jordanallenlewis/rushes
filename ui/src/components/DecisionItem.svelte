<script lang="ts">
  // The inspector's Item tab on Review: the selected decision, in order of importance. What it is and when, how sure
  // the agent was and why, what it turned down, then Keep and Reject. The edit plan's own terms sit under Details.
  import type { Decided } from '../lib/agentModel';
  import { spoken } from '../lib/conversation';
  import { confidenceWord } from '../lib/decisionGroups';
  import { alternative, type Change } from '../lib/changes';
  import { MusicPreview } from '../lib/musicPreview.svelte';
  import { stepName } from '../lib/stepNames';
  import { KIND_WORD, rowState } from '../lib/reviewFilters';
  import { outdated, type Decision, type FeedbackState } from '../lib/reviewModel';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { ReviewPack } from '../lib/types';
  import CaptionText from './CaptionText.svelte';
  import EmptyState from './EmptyState.svelte';
  import Icon from './Icon.svelte';
  import MusicTrack from './MusicTrack.svelte';
  import WordRow from './WordRow.svelte';

  let { s, d, canAnswer = true, children, feedback, pack = null, a = null, fps = 30, open = 0, onvote, onhear, onpreview, preview }: { canAnswer?: boolean; children?: import('svelte').Snippet; feedback?: FeedbackState; onpreview?: (d: Decision, change: Change | null) => void; preview?: Change | null; s: Session; d: Decision | null; pack?: ReviewPack | null; onhear?: (t: number) => void; a?: Decided | null; fps?: number; open?: number; onvote: (d: Decision, action: 'approve' | 'reject') => void } = $props();

  const caption = $derived(d?.kind === 'caption' ? pack?.captions.find((c) => c.id === d.id) ?? null : null);
  const worded = $derived(d?.kind === 'cut' && !!pack?.cuts.find((c) => c.id === d.id && !c.cold_open && c.words?.length));
  const track = $derived(d?.kind === 'sound' ? pack?.sound?.find((x) => x.id === d.id)?.track ?? null : null);
  const voted = $derived(d ? rowState(feedback ?? s.fb, d) : 'open');
  const conf = $derived(confidenceWord(a?.confidence ?? null));
  const music = new MusicPreview();
  $effect(() => { void d; return () => music.stop(); });
  function useInstead(change: Change) {
    music.stop();
    if (d) onpreview?.(d, null);
    s.edit((fb, changes) => {
      const votes = { ...fb.votes };
      delete votes[change.id];
      return { fb: { ...fb, votes }, changes: [...changes.filter(x => x.id !== change.id), change] };
    }, d?.id);
  }
  function nudge(c: Decision, frames: number) {
    const dt = frames / (fps || 30);
    s.edit((fb, changes) => {
      const id = `${c.id} time`; // beside new words, which are a change of their own
      const prev = changes.find((x) => x.id === id);
      const shift = ((prev?.value as { shift?: number } | undefined)?.shift ?? 0) + dt;
      return {
        fb,
        changes: [...changes.filter((x) => x.id !== id), { id, rev: c.rev, value: { shift: Math.round(shift * 1000) / 1000 }, t: c.t0, stage: 'captions', label: `move caption ${shift >= 0 ? '+' : ''}${shift.toFixed(2)} s` }],
      };
    });
  }
</script>

<div class="item" aria-label="Selected decision">
  {#if !d}
    <EmptyState icon="list" title="No decision here">
      <p>{open ? `${open} still open. Press ↓ for the next one, or pick one in the list.` : 'Pick a decision in the list to see why the agent made it.'}</p>
    </EmptyState>
  {:else}
    <header>
      <h2>{d.label}</h2>
      <p class="when"><span>{KIND_WORD[d.kind]}</span><span class="mono num">{fmtTime(d.t0, true)}{#if d.t1 > d.t0}{' – '}{fmtTime(d.t1, true)}{/if}</span>{#if voted !== 'open'}<span class="state {voted}">{voted}</span>{/if}</p>
    </header>
    {#if !canAnswer}
      <p class="text">{d.text}</p>
    {:else if d.votable}
      <div class="pair">
        <button class="btn" aria-pressed={voted === 'kept'} title={d.kind === 'removed' ? 'Leave out (A)' : 'Keep (A)'} onclick={() => onvote(d, 'approve')}><Icon name="check" size={14} />{d.kind === 'removed' ? voted === 'kept' ? 'Left out' : 'Leave out' : voted === 'kept' ? 'Kept' : 'Keep'}</button>
        <button class="btn" aria-pressed={voted === 'rejected'} title={d.kind === 'removed' ? 'Bring back (R)' : 'Reject (R)'} onclick={() => onvote(d, 'reject')}><Icon name="x" size={14} />{d.kind === 'cut' ? voted === 'rejected' ? 'Bring back' : 'Remove part' : d.kind === 'removed' ? voted === 'rejected' ? 'Brought back' : 'Bring back' : voted === 'rejected' ? 'Restore' : 'Remove'}</button>
      </div>
    {:else}
      <p class="muted">Shown for context: single words are cut or kept by the rules, not one by one.</p>
    {/if}

    {#if canAnswer}
    {#if caption}<CaptionText captions={pack?.captions} {s} {d} {caption} />{/if}
    {#if d.kind === 'cut' || d.kind === 'caption'}<WordRow {s} {pack} {d} {onhear} />{/if}
    {#if d.text && !caption && !worded}<p class="text">{d.text}</p>{/if}
    {@render children?.()}
    {#if track}<MusicTrack {s} {track} span={d.t1 - d.t0} />{/if}
    {/if}
    {#if d.stale}<p class="warn"><Icon name="warn" size={12} />Its stage ran on an older cut; run it again.</p>{/if}
    {#if outdated(s.fb, d)}<p class="warn"><Icon name="warn" size={12} />It changed since you voted on it.</p>{/if}

    {#if conf.word}
      <div class="conf" class:unsure={conf.badge === 'amber'}>
        <span class="label">Confidence</span>
        <div class="meter" role="meter" aria-label="How sure the agent was" aria-valuemin={0} aria-valuemax={100} aria-valuenow={conf.pct ?? 0} aria-valuetext="{conf.word}, {conf.pct}%"><i style="width:{conf.pct}%"></i></div>
        <span class="word">{conf.word} · <span class="num">{conf.pct}%</span></span>
      </div>
    {/if}
    {#if d.reason?.endsWith('?')}<p class="warn">{d.reason}</p>{/if}
    {#if a}
      {@const words = spoken(a)}
      <div class="why"><p>{words.did} {words.why}</p></div>
    {/if}
    {#if a?.rejected.length}
      <div class="instead">
        <span class="label">Instead of</span>
        <ul>
          {#each a.rejected as r}
            {@const change = alternative(d, r)}
            {@const applied = change && s.changes.some(c => c.id === change.id && c.label === change.label)}
            <li>
              <span class="alt"><b>{r.label}</b>{#if r.why}<small>{r.why}</small>{/if}</span>
              {#if canAnswer && change}
                {#if r.track && r.track !== 'none'}<button class="btn sm" onclick={() => music.listen(s, r.track!)}>{music.playing === r.track ? 'Stop' : 'Listen'}</button>{/if}
                {#if r.scale != null && onpreview}
                  {@const showing = preview?.id === change.id && preview.label === change.label}
                  <button class="btn sm" aria-pressed={showing} onclick={() => d && onpreview?.(d, showing ? null : change)}>{showing ? 'Show original' : 'Preview'}</button>
                {/if}
                <button class="btn sm" disabled={!!applied} onclick={() => useInstead(change)}>{applied ? 'Selected' : 'Use this instead'}</button>
              {/if}
            </li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if canAnswer && d.kind === 'caption'}
      <div class="nudge">
        <span class="label">Timing</span>
        <div><button class="btn sm" onclick={() => nudge(d, -1)} aria-label="Caption one frame earlier">&minus;1 frame</button><button class="btn sm" onclick={() => nudge(d, 1)} aria-label="Caption one frame later">+1 frame</button></div>
      </div>
    {/if}

    <details>
      <summary>Details</summary>
      <dl>
        <dt>Decision</dt><dd class="mono">{d.id}</dd>
        {#if d.rev}<dt>Revision</dt><dd class="mono">{d.rev}</dd>{/if}
        {#if a?.stage}<dt>Step</dt><dd>{stepName(a.stage)}</dd>{/if}
        {#if a?.why || d.reason}<dt>Original reason</dt><dd>{a?.why || d.reason}</dd>{/if}
        {#if a?.raw}<dt>Edit plan</dt><dd class="mono">{a.raw}</dd>{/if}
      </dl>
    </details>
  {/if}
</div>

<style>
  .item { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: var(--s-6); padding: var(--s-6); overflow: auto; }
  h2 { font-size: var(--fs-lg); font-weight: 550; line-height: var(--lh-lg); }
  .when { display: flex; align-items: center; gap: var(--s-4); margin-top: var(--s-1); color: var(--c-muted); font-size: var(--fs-sm); }
  .state { padding: 0 var(--s-3); border-radius: var(--r-xs); background: var(--c-hover); color: var(--c-text); font-weight: 600; }
  .state.rejected { background: transparent; box-shadow: inset 0 0 0 1px var(--c-line-strong); color: var(--c-muted); }
  .text { color: var(--c-text); text-wrap: pretty; }
  .warn { display: flex; align-items: center; gap: var(--s-3); color: var(--c-warning); font-size: var(--fs-sm); }
  .muted { color: var(--c-muted); font-size: var(--fs-sm); }
  .label { display: block; margin-bottom: var(--s-2); }
  .conf { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 0 var(--s-5); }
  .conf .label { grid-column: 1 / -1; }
  .meter { height: 4px; border-radius: var(--r-xs); background: var(--c-hover); overflow: hidden; }
  .meter i { display: block; height: 100%; border-radius: var(--r-xs); background: var(--c-text); }
  .conf.unsure .meter i { background: var(--c-warning); }
  .word { font-size: var(--fs-sm); color: var(--c-muted); white-space: nowrap; }
  .conf.unsure .word { color: var(--c-warning); }
  .why p { text-wrap: pretty; }
  .instead ul { display: flex; flex-direction: column; gap: var(--s-3); margin: 0; padding: 0; list-style: none; }
  .instead li { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); }
  .alt { display: flex; flex-direction: column; min-width: 0; }
  .alt b { font-weight: 500; }
  .alt small { color: var(--c-muted); font-size: var(--fs-sm); }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s-4); }
  .pair .btn { height: var(--h-md); }
  .pair:has([aria-pressed='true']) .btn[aria-pressed='false'] { color: var(--c-muted); }
  .pair .btn[aria-pressed='true'] { background: transparent; box-shadow: inset 0 0 0 1px var(--c-text); color: var(--c-text); }
  .nudge div { display: flex; gap: var(--s-4); }
  details { margin-top: auto; padding-top: var(--s-4); border-top: 1px solid var(--c-line); }
  summary { color: var(--c-muted); font-size: var(--fs-sm); }
  dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: var(--s-2) var(--s-5); margin-top: var(--s-4); font-size: var(--fs-sm); }
  dt { color: var(--c-muted); }
  dd { margin: 0; overflow-wrap: anywhere; }
  @media (pointer: coarse) {
    .pair .btn { height: var(--h-touch); }
    summary { min-height: var(--h-touch); display: flex; align-items: center; }
  }
</style>
