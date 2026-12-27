<script lang="ts">
  // The decision list: the primary surface of Review. One 52 px row per decision; the row's state is a 2 px bar on
  // its left. Keep and reject are keys on the selected row (A, R); the two buttons show on hover, focus and the
  // selected row, and always on touch.
  import { flip } from 'svelte/animate';
  import type { Decided } from '../lib/agentModel';
  import { reducedMotion } from '../lib/motion';
  import { FILTERS, filterDecisions, isUnsure, rowState, type FilterId } from '../lib/reviewFilters';
  import type { Decision, FeedbackState } from '../lib/reviewModel';
  import { outdated, tally } from '../lib/reviewModel';
  import { fmtTime } from '../lib/runModel';
  import Icon from './Icon.svelte';

  let {
    list,
    current,
    fb,
    filter = $bindable('all'),
    agent = new Map(),
    worth = new Set(),
    picture,
    onseek,
    onvote,
    onstay,
  }: {
    list: Decision[];
    /** Index in `list` of the decision under the playhead; -1 for none. */
    current: number;
    fb: FeedbackState;
    filter?: FilterId;
    /** The agent's own account of a decision, by decision id (how sure it was). */
    agent?: Map<string, Decided>;
    /** Ids of the decisions the agent would have you look at. */
    worth?: Set<string>;
    /** The address of a picture for a decision without words; null when there is none to show. */
    picture?: (d: Decision) => string | null;
    onseek: (d: Decision) => void;
    onvote: (d: Decision, a: 'approve' | 'reject') => void;
    /** Goes to the words that stayed; only where there is no panel beside the list that does. */
    onstay?: (t: number) => void;
  } = $props();

  const visible = $derived(filterDecisions(list, filter, agent, worth));
  const counts = $derived(tally(fb, list));
  const badge = $derived<Partial<Record<FilterId, number>>>({ worth: worth.size, unsure: list.filter((d) => isUnsure(agent.get(d.id))).length });
  const currentId = $derived(current >= 0 ? list[current]?.id : undefined);

  let box = $state<HTMLOListElement | null>(null);
  $effect(() => {
    const id = currentId;
    if (!id || !box) return;
    const el = box.querySelector<HTMLElement>(`[data-id="${CSS.escape(id)}"]`);
    if (!el) return;
    const r = el.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    if (r.top < b.top || r.bottom > b.bottom) el.scrollIntoView({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' });
  });
  function filterKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    e.stopPropagation();
    const at = FILTERS.findIndex((f) => f.id === filter);
    filter = FILTERS[(at + (e.key === 'ArrowRight' ? 1 : -1) + FILTERS.length) % FILTERS.length].id;
    const tabs = (e.currentTarget as HTMLElement).parentElement;
    requestAnimationFrame(() => tabs?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus());
  }
</script>

<section class="dl" aria-label="Decisions">
  <header>
    <h2 class="label">Decisions</h2>
    <span class="tally num">{counts.approved} kept · {counts.rejected} rejected · {counts.open} open</span>
  </header>
  <div class="filters" role="tablist" aria-label="Which decisions to list">
    {#each FILTERS as f (f.id)}
      <button role="tab" aria-selected={filter === f.id} tabindex={filter === f.id ? 0 : -1} data-filter={f.id} onclick={() => (filter = f.id)} onkeydown={filterKey}>{f.label}{#if badge[f.id] != null}{' '}<span class="n num">{badge[f.id]}</span>{/if}</button>
    {/each}
  </div>
  {#if !list.length}
    <p class="empty">No decisions yet: run at least up to the cut.</p>
  {:else if !visible.length}
    <p class="empty">{filter === 'worth' ? 'No review decisions were flagged for a closer look.' : filter === 'unsure' ? 'No review decisions were marked unsure.' : 'No decisions of this kind.'}</p>
  {:else}
    <ol bind:this={box}>
      {#each visible as d (d.id)}
        {@const v = fb.votes[d.id]}
        {@const state = rowState(fb, d)}
        {@const a = agent.get(d.id)}
        {@const still = d.shot ? picture?.(d) ?? null : null}
        <li class="dec" class:current={d.id === currentId} data-id={d.id} data-state={state} aria-current={d.id === currentId ? 'true' : undefined} animate:flip={{ duration: reducedMotion() ? 0 : 200 }}>
          {#if still}<img class="still" src={still} alt="" loading="lazy" />{/if}
          <!-- Space plays (a key of the view): it must not also press the row -->
          <button class="body" class:told={!!d.says} title={d.says ? `${d.text}\n${d.says}` : d.text} onclick={() => onseek(d)} onkeyup={(e) => { if (e.key === ' ') e.preventDefault(); }}>
            <span class="top">
              <span class="kind">{d.label}</span>
              <span class="tc mono num">{fmtTime(d.t0)}</span>
              {#if isUnsure(a)}<span class="unsure" title="The agent was unsure of this one ({Math.round((a?.confidence ?? 0) * 100)}%)"><Icon name="warn" size={12} /><span class="sr-only">unsure</span></span>{/if}
              {#if d.stale}<span class="tag stale" title="Its stage ran on an older cut; re-run it">stale</span>{/if}
              {#if outdated(fb, d)}<span class="tag" title="You voted on an earlier version of this decision">changed since your vote</span>{/if}
              {#if state !== 'open'}<span class="sr-only">{state}</span>{/if}
            </span>
            <span class="text">{d.text}</span>
            {#if d.says}<span class="says">{d.says}</span>{/if}
          </button>
          {#if d.stays && onstay && d.id === currentId}
            {@const stays = d.stays}
            <button class="btn sm stays" onclick={() => onstay(stays.out0)}><Icon name="play" size={12} /><span>What stays: “{stays.text}”</span><span class="num">{fmtTime(stays.out0)}</span></button>
          {/if}
          <span class="acts">
            {#if !d.votable}<span class="ro" title="Shown for context: single words are cut or kept by the rules, not one by one">info</span>{:else}
              <button class="yn" class:yes={v?.action === 'approve'} aria-pressed={v?.action === 'approve'} aria-label="Keep {d.label}" title="Keep (A)" onclick={() => onvote(d, 'approve')}><Icon name="check" size={14} /></button>
              <button class="yn" class:no={v?.action === 'reject'} aria-pressed={v?.action === 'reject'} aria-label="Reject {d.label}" title="Reject (R)" onclick={() => onvote(d, 'reject')}><Icon name="x" size={14} /></button>
            {/if}
          </span>
        </li>
      {/each}
    </ol>
  {/if}
</section>

<style>
  .dl { container-type: inline-size; display: flex; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden; background: var(--c-surface); }
  header { flex: none; display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); min-height: var(--h-md); padding: var(--s-2) var(--s-5) 0; }
  /* larger text: the counts go under the heading instead of out of the pane */
  header { flex-wrap: wrap; column-gap: var(--s-4); row-gap: 0; }
  .tally { color: var(--c-muted); font-size: var(--fs-sm); }
  .filters { flex: none; display: flex; flex-wrap: wrap; padding: var(--s-2) var(--s-2) var(--s-4); border-bottom: 1px solid var(--c-line); }
  .filters button { display: inline-flex; align-items: center; gap: var(--s-1); height: var(--h-xs); padding: 0 var(--s-3); border: 0; border-radius: var(--r-xs); background: transparent; color: var(--c-muted); font-size: var(--fs-sm); font-weight: 500; white-space: nowrap; transition: background-color var(--m-fast) var(--ease), color var(--m-fast) var(--ease); }
  .filters button:hover { color: var(--c-text); }
  .filters button[aria-selected='true'] { background: var(--c-hover); color: var(--c-text); }
  .n { color: var(--c-faint); }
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
  /* the line under the selected row, where no panel beside the list has it */
  .dec:has(.stays) { flex-wrap: wrap; }
  .dec:has(.stays) .body { flex-basis: 60%; }
  .stays { position: relative; z-index: 1; order: 1; background: var(--c-surface); flex: 0 1 100%; height: auto; min-height: var(--h-xs); margin: 0 var(--s-5) var(--s-4) var(--s-6); padding-block: var(--s-2); justify-content: flex-start; text-align: left; white-space: normal; }
  @media (pointer: coarse) { .stays { min-height: var(--h-touch); } }
  .body.told { padding-block: var(--s-3); }
  .still { flex: none; align-self: center; width: 64px; height: 36px; margin-left: var(--s-6); border-radius: var(--r-xs); background: var(--c-raised); object-fit: cover; }
  .still + .body { padding-left: var(--s-4); }
  .top { display: flex; align-items: center; gap: var(--s-3); min-width: 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); white-space: nowrap; }
  .kind { overflow: hidden; text-overflow: ellipsis; }
  .tc { color: var(--c-muted); }
  .unsure { display: inline-grid; color: var(--c-warning); }
  .tag { padding: 0 var(--s-2); border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-micro); font-weight: 600; }
  .tag.stale { background: var(--c-warning-tint); color: var(--c-warning); }
  .text { overflow: hidden; color: var(--c-text); font-size: var(--fs-md); font-weight: 450; line-height: var(--lh-md); text-overflow: ellipsis; white-space: nowrap; }
  /* large text: what is decided wraps instead of being cut */
  @container (max-width: 16em) { .body { padding-block: var(--s-3); } .top { flex-wrap: wrap; white-space: normal; } .text, .says { overflow-wrap: anywhere; white-space: normal; } }
  /* why it was cut: a second quiet line, whole on a narrow pane */
  .says { overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); text-overflow: ellipsis; white-space: nowrap; }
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
  .yn.yes { color: var(--c-text); background: color-mix(in oklch, var(--c-text) 12%, transparent); }
  .yn.no { color: var(--c-text); box-shadow: inset 0 0 0 1px var(--c-line-strong); }
  .ro { padding: 0 var(--s-3); color: var(--c-faint); font-size: var(--fs-sm); }
  .empty { padding: var(--s-6) var(--s-5); color: var(--c-muted); }
  @media (pointer: coarse) {
    header { height: auto; padding-top: var(--s-4); }
    .filters { gap: var(--s-4); padding-right: var(--s-4); padding-left: var(--s-4); }
    .filters button { height: var(--h-touch); min-width: var(--h-touch); }
    .dec { gap: var(--s-4); padding: var(--s-2) var(--s-4); }
    .dec::before { left: var(--s-2); }
    .body { min-height: var(--h-touch); padding-right: 0; padding-left: var(--s-4); }
    .acts { position: static; opacity: 1; gap: var(--s-4); padding-left: 0; background: none; }
    .dec.current .acts { background: none; }
    .yn { width: var(--h-touch); height: var(--h-touch); }
  }
  /* a phone: one row of kinds that slides sideways, so the first decision is in view under the picture */
  @media (max-width: 600px) {
    .filters { flex-wrap: nowrap; gap: var(--s-1); padding-block: 0; overflow-x: auto; scrollbar-width: none; }
    .filters button { flex: none; }
  }
</style>
