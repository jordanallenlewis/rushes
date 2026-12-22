<script lang="ts">
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { fmtTime } from '../lib/runModel';
  import { addNote, removeNote } from '../lib/reviewModel';
  import Icon from './Icon.svelte';
  import type { NoteMark } from '../lib/types';
  import { applies } from '../lib/changes';
  import { proposeDirection } from '../lib/direct';

  // One bar under the transport for both things you say about the video: a note at the playhead (a pin on the
  // timeline) and a direction to the agent in plain words (a proposed change, made so on Apply). Under it, what is
  // pending. The look sliders (`--set` overrides for a draft run, R1) open from the bar. Missing capabilities show as
  // "coming soon", never as a dead button.
  let {
    s,
    selected = null,
    at = 0,
    mode = $bindable('note'),
    ondraft,
    onseek,
    marking = $bindable(false),
    takeMark,
  }: {
    s: Session;
    selected?: string | null;
    at?: number;
    mode?: 'note' | 'direct';
    ondraft?: () => void;
    onseek?: (t: number) => void;
    /** #601: the note is drawn on the paused frame; `takeMark` gives what was drawn (or the decision picked). */
    marking?: boolean;
    takeMark?: () => NoteMark | null;
  } = $props();

  let text = $state('');
  let field = $state<HTMLInputElement | null>(null);
  let blur = $state(0.8);
  let skin = $state(0.5);
  let previewing = $state(false);
  let lookOpen = $state(false); // the look sliders live in a drawer so the player keeps its height at 1080p
  let asking = $state(false);

  /** Put the caret in the bar, in the given mode (the N and D keys). */
  export function focus(next: 'note' | 'direct') {
    mode = next;
    field?.focus();
  }
  async function submit() {
    const clean = text.trim();
    if (!clean || asking) return;
    if (mode === 'note') {
      const mark = marking ? (takeMark?.() ?? null) : null;
      s.edit((fb, changes) => ({ fb: addNote(fb, at, clean, mark), changes }));
      marking = false;
      text = '';
      field?.blur();
      return;
    }
    asking = true;
    if (await proposeDirection(s, clean, at, selected)) text = '';
    asking = false;
  }
  function modeKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    e.stopPropagation();
    mode = mode === 'note' ? 'direct' : 'note';
    const group = (e.currentTarget as HTMLElement).parentElement;
    requestAnimationFrame(() => group?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus());
  }
  async function previewLook() {
    if (!app.caps.draft) return app.toast('info', 'Live look previews need draft renders (R1), coming soon.');
    previewing = true;
    try {
      // A draft run streams no events (R1): poll the run, then reload the draft proxy.
      const run = await app.client.run(s.take, { profile: s.profile, tier: 'draft', height: 480, set: [`bokeh.strength=${blur}`, `skin.strength=${skin}`] });
      app.toast('info', 'Rendering a draft with the new look');
      let r = run;
      while (r.state === 'running' || r.state === 'paused') {
        await new Promise((ok) => setTimeout(ok, 1500));
        r = await app.client.runInfo(run.run_id);
      }
      if (r.state === 'done') {
        app.toast('ok', 'Draft ready');
        ondraft?.();
      } else app.toast('error', `The draft run ${r.state}${r.stderr_tail ? `: ${r.stderr_tail.split('\n').filter(Boolean).pop()}` : ''}`);
    } catch (e) {
      app.error(e, 'Could not start the draft');
    } finally {
      previewing = false;
    }
  }
  const groups = $derived([
    { label: 'Proposed · Apply makes them so', list: s.changes.filter(applies), kept: false },
    { label: 'Not applied · kept as notes', list: s.changes.filter((c) => !applies(c)), kept: true },
  ]);
</script>

<section class="shape" aria-label="Shape the video">
  <form class="bar" onsubmit={(e) => (e.preventDefault(), void submit())}>
    <div class="seg" role="radiogroup" aria-label="What you are writing">
      <button type="button" role="radio" aria-checked={mode === 'note'} tabindex={mode === 'note' ? 0 : -1} title="A note at the playhead (N)" onclick={() => focus('note')} onkeydown={modeKey}>Note</button>
      <button type="button" role="radio" aria-checked={mode === 'direct'} tabindex={mode === 'direct' ? 0 : -1} title="A direction for the agent (D)" onclick={() => focus('direct')} onkeydown={modeKey}>Direct</button>
    </div>
    <input
      bind:this={field}
      bind:value={text}
      placeholder={mode === 'note' ? `Note at ${fmtTime(at, true)}…` : 'Tell the agent: “hold this 2 seconds longer”, “remove this”, “captions at the top”…'}
      aria-label={mode === 'note' ? 'Note at the playhead' : 'Direction for the agent'}
      onkeydown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); field?.blur(); } }}
    />
    <span class="kbd" aria-hidden="true">{mode === 'note' ? 'N' : 'D'}</span>
    {#if mode === 'note' && takeMark}
      <button type="button" class="btn sm ghost" aria-pressed={marking} data-command="review.mark" title="Point the note at a spot: draw a circle, box or arrow on the paused frame; with nothing drawn it points at the decision picked in the list" onclick={() => (marking = !marking)}><Icon name="pencil" size={12} />Mark</button>
    {/if}
    <button class="btn sm" disabled={!text.trim() || asking}>{#if mode === 'direct'}<Icon name="send" size={12} />Propose{:else}Add{/if}</button>
    <button type="button" class="btn sm ghost" aria-expanded={lookOpen} aria-controls="look-drawer" onclick={() => (lookOpen = !lookOpen)}>Look<Icon name={lookOpen ? 'up' : 'down'} size={12} /></button>
  </form>

  {#if lookOpen}
    <div class="look enter" id="look-drawer">
      <label class="slider">
        <span>Background blur <b class="num">{blur.toFixed(2)}</b></span>
        <input type="range" min="0" max="1.5" step="0.05" bind:value={blur} />
      </label>
      <label class="slider">
        <span>Skin evening <b class="num">{skin.toFixed(2)}</b></span>
        <input type="range" min="0" max="0.8" step="0.05" bind:value={skin} />
      </label>
      <button class="btn sm" disabled={previewing} onclick={previewLook} title={app.caps.draft ? 'Render a draft with these values' : 'Coming soon: needs draft renders (R1)'}>
        Preview draft{#if !app.caps.draft}<span class="soon">soon</span>{/if}
      </button>
    </div>
  {/if}

  {#if s.changes.length || s.fb.notes.length}
    <div class="pending">
      {#each groups as g (g.label)}
        {#if g.list.length}
          <div class="proposed" class:kept={g.kept}>
            <span class="label">{g.label}</span>
            <ul>
              {#each g.list as c (c.id)}<li><span>{c.label}</span><button class="x" aria-label="Drop {c.label}" onclick={() => s.edit((fb, ch) => ({ fb, changes: ch.filter((x) => x.id !== c.id) }))}><Icon name="x" size={12} /></button></li>{/each}
            </ul>
          </div>
        {/if}
      {/each}
      {#if s.fb.notes.length}
        <div class="proposed notes">
          <span class="label">Notes</span>
          <ul>
            {#each s.fb.notes as n, i (i)}
              <li><button class="at mono num" title="Go to this note" onclick={() => onseek?.(n.t)}>{fmtTime(n.t, true)}</button><span>{n.text}</span><button class="x" aria-label="Remove note" onclick={() => s.edit((fb, ch) => ({ fb: removeNote(fb, i), changes: ch }))}><Icon name="x" size={12} /></button></li>
            {/each}
          </ul>
        </div>
      {/if}
    </div>
  {/if}
</section>

<style>
  .shape { flex: none; display: flex; flex-direction: column; min-height: 0; border-top: 1px solid var(--c-line); }
  .bar { flex: none; display: flex; align-items: center; gap: var(--s-4); height: 36px; padding: 0 var(--s-4); }
  .bar input { flex: 1; min-width: 0; height: var(--h-sm); padding: 0 var(--s-2); border: 0; background: transparent; color: var(--c-text); }
  .bar input::placeholder { color: var(--c-faint); }
  .bar input:focus-visible { outline: none; }
  .bar:focus-within { box-shadow: inset 0 -1px 0 var(--c-accent); }
  .look { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-6); padding: var(--s-3) var(--s-5) var(--s-4); }
  .slider { display: flex; flex-direction: column; gap: var(--s-1); min-width: 200px; flex: 1; font-size: var(--fs-sm); color: var(--c-muted); }
  .slider b { color: var(--c-text); font-weight: 600; }
  input[type='range'] { accent-color: var(--c-accent); width: 100%; }
  .soon { margin-left: var(--s-3); font-size: var(--fs-sm); color: var(--c-warning); }
  .pending { display: flex; flex-direction: column; gap: var(--s-3); max-height: 84px; overflow: auto; padding: var(--s-2) var(--s-5) var(--s-4); }
  .proposed { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--s-3) var(--s-4); }
  .proposed ul { display: contents; list-style: none; }
  .proposed li { display: inline-flex; align-items: center; gap: var(--s-2); min-height: var(--h-xs); padding-left: var(--s-4); border-radius: var(--r-xs); background: var(--c-raised); font-size: var(--fs-sm); }
  .proposed.kept li { color: var(--c-muted); }
  .proposed.notes li { padding-left: 0; }
  .at { height: var(--h-xs); padding: 0 var(--s-3); border: 0; border-radius: var(--r-xs); background: transparent; color: var(--c-muted); font-size: var(--fs-sm); }
  .at:hover { color: var(--c-text); }
  .x { display: grid; place-items: center; width: var(--h-xs); height: var(--h-xs); padding: 0; border: 0; border-radius: var(--r-xs); background: transparent; color: var(--c-muted); }
  .x:hover { background: var(--c-hover); color: var(--c-text); }
  @media (pointer: coarse) {
    .bar { height: auto; padding-top: var(--s-2); padding-bottom: var(--s-2); }
    .bar input { height: var(--h-touch); }
    .bar .kbd { display: none; }
    .pending { max-height: 160px; }
    .proposed { gap: var(--s-4); }
    .proposed li { gap: var(--s-4); }
  }
  @media (max-width: 1099px) { .pending { max-height: none; } }
  @media (max-width: 600px) {
    .bar { flex-wrap: wrap; height: auto; padding: var(--s-3); }
    .bar input { flex-basis: 160px; }
    .bar .kbd { display: none; }
  }
</style>
