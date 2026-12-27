<script lang="ts">
  import { MusicPreview } from '../lib/musicPreview.svelte';
  import type { Session } from '../lib/session.svelte';
  import { tick, type Snippet } from 'svelte';
  import { decisionQuestion } from '../lib/conversation';
  import { alternative, type Change } from '../lib/changes';
  import type { Decided } from '../lib/agentModel';
  import { isUnsure, rowState, inVideo } from '../lib/reviewFilters';
  import type { Decision, FeedbackState } from '../lib/reviewModel';
  import { outdated } from '../lib/reviewModel';
  import { fmtTime } from '../lib/runModel';
  import Icon from './Icon.svelte';

  let {
    list,
    current,
    fb,
    applied = {},
    next = [],
    checks = [], parts, extra, s, onanswered, onuse, onpreview, preview, partsOpen = false,
    agent = new Map(),
    picture,
    onseek, onfocusrow, canAnswer = true,
    onvote,
  }: {
    list: Decision[];
    /** Index in `list` of the decision under the playhead; -1 for none. */
    current: number;
    fb: FeedbackState;
    applied?: Record<string, string>;
    next?: string[];
    checks?: Decision[];
    s?: Session;
    onanswered?: () => void;
    parts?: Decision[];
    extra?: Snippet;
    onuse?: (d: Decision, change: Change) => void;
    onpreview?: (d: Decision, change: Change | null) => void;
    preview?: Change | null;
    partsOpen?: boolean;
    /** The agent's own account of a decision, by decision id (how sure it was). */
    agent?: Map<string, Decided>;
    /** The address of a picture for a decision without words; null when there is none to show. */
    picture?: (d: Decision) => string | null;
    canAnswer?: boolean;
    onfocusrow?: (d: Decision) => void;
    onseek: (d: Decision) => void;
    onvote: (d: Decision, a: 'approve' | 'reject') => void;
  } = $props();

  const music = new MusicPreview();
  $effect(() => () => music.stop());

  function focusRow(e: FocusEvent) {
    const button = e.target;
    if (!(button instanceof HTMLElement) || !button.matches(':focus-visible')) return;
    const row = button.closest<HTMLElement>('[data-id], [data-check]');
    const id = row?.dataset.id ?? row?.dataset.check;
    const d = list.find(item => item.id === id);
    if (d) onfocusrow?.(d);
  }

  async function answer(d: Decision, change?: Change | null, keep = false) {
    music.stop();
    if (change && onuse) onuse(d, change);
    else onvote(d, keep ? 'approve' : 'reject');
    onanswered?.();
    await tick();
    if (document.activeElement === document.body) {
      document.querySelector<HTMLElement>('.dl .question, .dl .answers button, .dl summary')?.focus();
    }
  }

  const currentId = $derived(list[current]?.id);
  // An autosave or a new cut can replace the rows while someone is working through them.
  const opened = $state<Record<string, boolean>>({});
  $effect(() => { opened.Parts = partsOpen; });
  const groups = $derived([
    { name: 'Parts', rows: parts ?? list.filter(d => inVideo(d, fb)) },
    { name: 'Left out', rows: list.filter(d => d.kind === 'trim' || (['cut', 'removed'].includes(d.kind) && !inVideo(d, fb))) },
    { name: 'Sound', rows: list.filter(d => d.kind === 'sound') },
    { name: 'Look', rows: list.filter(d => ['graphic', 'overlay', 'move', 'picture', 'chapter'].includes(d.kind)) },
    { name: 'Captions', rows: list.filter(d => d.kind === 'caption') },
  ]);
</script>

<section class="dl" aria-label="Decisions" onfocusin={focusRow}>
  {#each checks as d (d.id)}
    {@const a = agent.get(d.id)}
    {@const still = picture?.(d)}
    {@const choice = a?.rejected.find(r => alternative(d, r))}
    {@const other = choice && alternative(d, choice)}
    {@const trying = !!other && preview?.id === other.id}
    <article data-check={d.id}>
      <button class="question" onclick={() => onseek(d)}>
        {#if still}<img alt="" src={still} loading="lazy" />{/if}
        <span><small class="num">{d.label} · {fmtTime(d.t0)}</small>
          {d.reason?.endsWith('?') ? d.reason : a ? decisionQuestion(a).ask : d.stale || outdated(fb, d) ? 'Does this still fit the new cut?' : d.text}
        </span>
      </button>
      {#if choice}
        <div class="choice">{choice.label}
          {#if choice.scale != null && other && onpreview}<button class="btn sm ghost" aria-pressed={trying} onclick={() => onpreview?.(d, trying ? null : other)}>{trying ? 'Show original' : 'Preview'}</button>
          {:else if s && choice.track && choice.track !== 'none'}<button class="btn sm ghost" onclick={() => music.listen(s!, choice.track!)}>{music.playing === choice.track ? 'Stop' : 'Listen'}</button>{/if}
        </div>
      {:else}
        <div class="choice">{d.kind === 'removed' ? 'Bring this part back' : d.kind === 'cut' ? 'Leave this part out' : 'Remove ' + d.label.toLowerCase()}</div>
      {/if}
      <div class="answers">
        <button class="btn" onclick={() => answer(d, null, true)}>{d.kind === 'removed' ? 'Leave out' : 'Keep'}</button>
        <button class="btn" title={other?.label ?? (d.kind === 'removed' ? 'Bring back' : 'Remove ' + d.label)} onclick={() => answer(d, other)}>Use that instead</button>
      </div>
    </article>
  {/each}
  {@render extra?.()}
  {#each groups as group (group.name)}
    {#if group.rows.length}
    <details bind:open={opened[group.name]}>
      <summary>{group.name} <span class="num">{group.rows.length}</span></summary>
      <ol>
      {#each group.rows as d (d.id)}
        {@const v = fb.votes[d.id]}
        {@const state = rowState(fb, d)}
        {@const a = agent.get(d.id)}
        {@const still = d.shot ? picture?.(d) ?? null : null}
        <li class="dec" class:current={d.id === currentId} data-id={d.id} data-state={state} aria-current={d.id === currentId ? 'true' : undefined}>
          {#if still}<img class="still" src={still} alt="" loading="lazy" />{/if}
          <!-- Space plays (a key of the view): it must not also press the row -->
          <button class="body" title={d.text} onclick={() => onseek(d)} onkeyup={(e) => { if (e.key === ' ') e.preventDefault(); }}>
            <span class="top">
              <span class="kind">{d.label}</span>
              <span class="tc mono num">{fmtTime(d.t0)}</span>
              {#if isUnsure(a)}<span class="unsure" title="The agent was unsure of this one ({Math.round((a?.confidence ?? 0) * 100)}%)"><Icon name="warn" size={12} /><span class="sr-only">unsure</span></span>{/if}
              {#if d.stale}<span class="tag stale" title="Its stage ran on an older cut; re-run it">Check after update</span>{/if}
              {#if outdated(fb, d)}<span class="tag" title="You voted on an earlier version of this decision">changed since your vote</span>{/if}
              {#if next.includes(d.id)}<span class="tag">In the next video</span>
              {:else if d.id in applied && (!v || (v.action === 'reject' && v.rev === applied[d.id]))}<span class="tag">In the video</span>{/if}
              {#if state !== 'open'}<span class="sr-only">{state}</span>{/if}
            </span>
            <span class="text">{#if d.kind === 'cut' && d.reason?.endsWith('?')}{d.reason} {/if}{d.text}</span>
          </button>
          {#if canAnswer}<span class="acts">
            {#if !d.votable}<span class="ro" title="Shown for context: single words are cut or kept by the rules, not one by one">info</span>{:else}
              <button class="yn" aria-pressed={v?.action === 'approve'} aria-label={d.kind === 'removed' ? 'Leave out' : 'Keep ' + d.label} title={d.kind === 'removed' ? 'Leave out (A)' : 'Keep (A)'} onclick={() => onvote(d, 'approve')}><Icon name="check" size={14} /></button>
              <button class="yn" aria-pressed={v?.action === 'reject'} aria-label={d.kind === 'removed' ? 'Bring back' : 'Reject ' + d.label} title={d.kind === 'removed' ? 'Bring back (R)' : 'Reject (R)'} onclick={() => onvote(d, 'reject')}><Icon name="x" size={14} /></button>
            {/if}
          </span>{/if}
        </li>
      {/each}
      </ol>
    </details>
    {/if}
  {/each}
</section>

<style>
  .dl { flex: 1; container-type: inline-size; min-width: 0; overflow: auto; background: var(--c-surface); }
  article { padding: var(--s-4); border-bottom: 1px solid var(--c-line); }
  .question { display: flex; align-items: center; gap: var(--s-4); text-align: left; color: inherit; background: transparent; border: 0; padding: 0; width: 100%; }
  .question small { display: block; color: var(--c-muted); }
  .question img { width: min(32%, 120px); aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--r-sm); }
  .choice, .answers { display: flex; gap: var(--s-2); align-items: center; margin-top: var(--s-3); }
  .choice { justify-content: space-between; color: var(--c-muted); }
  .answers button { flex: auto; }
  summary { padding: var(--s-4) var(--s-5); cursor: pointer; border-bottom: 1px solid var(--c-line); }
  summary:hover, .question:hover { background: var(--c-hover); }
  summary span { float: right; color: var(--c-muted); }
  @media (pointer: coarse) { .btn, summary { min-height: var(--h-touch); } }
  ol { flex: 1; min-height: 0; margin: 0; padding: var(--s-2) 0; overflow: auto; list-style: none; }
  .dec { position: relative; display: flex; align-items: stretch; min-height: 52px; transition: background-color var(--m-fast) var(--ease); }
  /* the state bar: open, kept, rejected */
  .dec::before { content: ''; position: absolute; top: var(--s-3); bottom: var(--s-3); left: var(--s-3); width: 2px; background: var(--c-line); }
  .dec[data-state='kept']::before { background: var(--c-text); }
  .dec[data-state='rejected']::before { background: var(--c-faint); }
  .dec:hover { background: var(--c-raised); }
  .dec.current { background: var(--c-hover); }
  .body { flex: 1; min-width: 0; display: flex; flex-direction: column; justify-content: center; gap: var(--s-1); padding: 0 var(--s-5) 0 var(--s-6); border: 0; background: none; color: inherit; text-align: left; }
  .body:focus-visible { outline-offset: -2px; }
  .still { flex: none; align-self: center; width: 64px; height: 36px; margin-left: var(--s-6); border-radius: var(--r-xs); background: var(--c-raised); object-fit: cover; }
  .still + .body { padding-left: var(--s-4); }
  .top { max-width: 100%; display: flex; align-items: center; gap: var(--s-3); min-width: 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); white-space: nowrap; }
  .kind { overflow: hidden; text-overflow: ellipsis; }
  .tc { color: var(--c-muted); }
  .unsure { display: inline-grid; color: var(--c-warning); }
  .tag { padding: 0 var(--s-2); border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-micro); font-weight: 600; }
  .tag.stale { background: var(--c-warning-tint); color: var(--c-warning); }
  .text { overflow: hidden; color: var(--c-text); font-size: var(--fs-md); font-weight: 450; line-height: var(--lh-md); text-overflow: ellipsis; white-space: nowrap; }
  /* large text: what is decided wraps instead of being cut */
  @container (max-width: 16em) { .body { padding-block: var(--s-3); } .top { flex-wrap: wrap; white-space: normal; } .text { overflow-wrap: anywhere; white-space: normal; } }
  .dec[data-state='rejected'] .text { color: var(--c-faint); text-decoration: line-through; }
  /* keep and reject: on the row you point at, the row you are on, and a row that has an answer */
  .acts { position: absolute; top: 0; right: var(--s-4); bottom: 0; display: flex; align-items: center; gap: var(--s-2); padding-left: var(--s-6); opacity: 0; background: linear-gradient(to right, transparent, var(--c-raised) var(--s-6)); transition: opacity var(--m-fast) var(--ease); }
  .dec.current .acts { background: linear-gradient(to right, transparent, var(--c-hover) var(--s-6)); }
  .dec:hover .acts, .dec:focus-within .acts, .dec.current .acts { opacity: 1; }
  .yn { display: grid; place-items: center; width: var(--h-xs); height: var(--h-xs); padding: 0; border: 0; border-radius: var(--r-xs); background: transparent; color: var(--c-muted); transition: background-color var(--m-fast) var(--ease), color var(--m-fast) var(--ease); }
  /* 24 px to look at, 40 px high to press: the row is 52 px, and the two share the room between them */
  @media (pointer: fine) {
    .yn { position: relative; }
    .yn::before { content: ''; position: absolute; inset: -8px -2px; }
    .yn:first-child::before { left: -8px; }
    .yn:last-child::before { right: -8px; }
  }
  .yn:active { transform: scale(0.94); }
  .yn:hover { background: color-mix(in oklch, var(--c-text) 12%, transparent); color: var(--c-text); }
  .yn[aria-pressed='true'] { color: var(--c-text); box-shadow: inset 0 0 0 1px var(--c-text); }
  .ro { padding: 0 var(--s-3); color: var(--c-faint); font-size: var(--fs-sm); }
  @media (pointer: coarse) {
    .dec { gap: var(--s-4); padding: var(--s-2) var(--s-4); }
    .dec::before { left: var(--s-2); }
    .body { min-height: var(--h-touch); padding-right: 0; padding-left: var(--s-4); }
    .acts { position: static; opacity: 1; gap: var(--s-4); padding-left: 0; background: none; }
    .dec.current .acts { background: none; }
    .yn { width: var(--h-touch); height: var(--h-touch); }
  }
  /* a phone: one row of kinds that slides sideways, so the first decision is in view under the picture */
  @media (max-width: 600px) {
  }
</style>
