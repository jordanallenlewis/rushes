<script lang="ts">
  import { msg } from '../lib/locale';
  import { tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { Session } from '../lib/session.svelte';
  import { shell } from '../lib/shell.svelte';
  import { fmtTime } from '../lib/runModel';
  import { addNote, removeNote } from '../lib/reviewModel';
  import Icon from './Icon.svelte';
  import LookStrip from './LookStrip.svelte';
  import type { Comparison } from '../lib/lookFrame';
  import type { ReviewPack } from '../lib/types';
  import SubtitleChoice from './SubtitleChoice.svelte';
  import type { NoteMark, SubtitleChoice as Choice } from '../lib/types';
  import { applies, subtitleChange } from '../lib/changes';

  // One bar under the transport for a note at the playhead (a pin on the timeline). What you tell the agent goes in the
  // agent panel's one box (the D key), where a change waits here with the others until Apply. Under the bar, what is
  // pending. The look sliders (`--set` overrides for a draft run, R1) open from the bar. What the server
  // cannot do is not shown.
  let {
    s, pack, preview = $bindable(null), onshow,
    at = 0,
    ondraft,
    onseek,
    marking = $bindable(false),
    takeMark,
    folded = false,
    onunfold,
  }: {
    s: Session;
    pack?: ReviewPack | null; preview?: Comparison | null; onshow?: (t: number) => void;
    /** what is picked in the list (kept for the callers; a note is about the playhead) */
    selected?: string | null;
    at?: number;
    ondraft?: () => void;
    onseek?: (t: number) => void;
    /** #601: the note is drawn on the paused frame; `takeMark` gives what was drawn (or the decision picked). */
    marking?: boolean;
    takeMark?: () => NoteMark | null;
    /** A phone: the bar is put away with the picture's tools (what is pending stays); a note asked for opens them. */
    folded?: boolean;
    onunfold?: () => void;
  } = $props();

  // a note that was not added yet is still here after a reload
  let text = $state(untrack(() => s.note?.text ?? ''));
  let editing = $state(untrack(() => !!s.note));
  let noteAt = $state(untrack(() => s.note?.at ?? 0));
  $effect(() => { s.note = editing && text ? { at: noteAt, text } : null; });
  let field = $state<HTMLInputElement | null>(null);
  let blur = $state(0.8);
  let skin = $state(0.5);
  let previewing = $state(false);
  let lookOpen = $state(false); // the look sliders live in a drawer so the player keeps its height at 1080p
  $effect(() => { if (!lookOpen || folded) preview = null; });
  const captions = $derived(s.edits.view?.captions);
  const shown = (mode: unknown, burn: unknown): Choice => mode === 'off' ? 'off' : burn ? 'on' : 'shorts';
  const pending = $derived(captions && !captions.lock ? s.feedbackFile().profile : undefined);
  const subtitles = $derived(shown(pending?.['captions.mode'] ?? captions?.mode, pending?.['captions.burn'] ?? captions?.burn));

  function chooseSubtitles(choice: Choice) {
    const base = captions;
    if (!base || base.lock) return;
    s.edit((fb, changes) => {
      const rest = changes.filter((c) => !c.profile || !('captions.burn' in c.profile || 'captions.mode' in c.profile));
      if (choice === shown(base.mode, base.burn)) return { fb, changes: rest };
      const profile = choice === 'off' ? { 'captions.mode': 'off' }
        : { 'captions.burn': choice === 'on', ...(base.mode === 'off' ? { 'captions.mode': 'running' } : {}) };
      return { fb, changes: [...rest, subtitleChange(profile)] };
    });
  }

  /** Put the caret in the bar (the N key). */
  export async function focus() {
    if (!editing) noteAt = at;
    editing = true;
    onunfold?.();
    await tick();
    field?.focus();
  }
  function closeNote() {
    editing = marking = false;
    text = '';
  }
  function sendNote() {
    if (s.draft) return app.toast('info', 'Finish the message in the agent panel first. Your note is still here.');
    s.draft = text;
    s.point = { at: noteAt, label: fmtTime(noteAt, true) };
    closeNote();
    shell.talk();
  }
  function submit() {
    const clean = text.trim();
    if (!clean) return;
    const mark = marking ? (takeMark?.() ?? null) : null;
    s.edit((fb, changes) => ({ fb: addNote(fb, noteAt, clean, mark), changes }));
    closeNote();
  }
  async function previewLook() {
    previewing = true;
    try {
      // A draft run streams no events (R1): poll the run, then reload the draft proxy.
      const run = await app.client.run(s.take, { profile: s.profile, tier: 'draft', height: 480, set: [`bokeh.strength=${blur}`, `skin.strength=${skin}`] });
      app.toast('info', 'Rendering a draft with the new look');
      let r = run;
      while (['running', 'paused', 'checking'].includes(r.state)) {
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

<section class="shape" class:bare={folded && !s.changes.length && !s.fb.notes.length} aria-label="Shape the video">
  <form class="bar" hidden={folded} onsubmit={(e) => (e.preventDefault(), submit())}>
    {#if !editing}
      <button type="button" class="btn sm" data-command="review.note" onclick={focus}><Icon name="note" size={14} />Add note <span class="kbd" aria-hidden="true">N</span></button>
    {:else}
      <span class="label-note"><Icon name="note" size={14} /></span>
      <input
        bind:this={field}
        bind:value={text} maxlength="2000"
        placeholder={`Note at ${fmtTime(noteAt, true)}…`}
        aria-label="Note at the playhead"
        onkeydown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); if (!text) closeNote(); else field?.blur(); } }}
      />
      <span class="kbd" aria-hidden="true">N</span>
      {#if takeMark}
        <button type="button" class="btn sm ghost" aria-pressed={marking} data-command="review.mark" title="Point the note at a spot: draw a circle, box or arrow on the paused frame; with nothing drawn it points at the decision picked in the list" onclick={() => (marking = !marking)}><Icon name="pencil" size={12} />Mark</button>
      {/if}
      <button class="btn sm" disabled={!text.trim()}>Add</button>
      {#if text.trim() && app.caps.thread}
        <button type="button" class="btn sm" onclick={sendNote}><Icon name="bot" size={12} />Send to agent</button>
      {:else if !text}
        <button type="button" class="btn sm ghost" onclick={closeNote}>Cancel</button>
      {/if}
    {/if}
    {#if app.caps.draft || captions}<button type="button" class="btn sm ghost" aria-expanded={lookOpen} aria-controls="look-drawer" onclick={() => (lookOpen = !lookOpen)}>Look<Icon name={lookOpen ? 'up' : 'down'} size={12} /></button>{/if}
  </form>

  {#if lookOpen && !folded}
    <div class="look enter" id="look-drawer">
      {#if pack && onshow && app.caps.live_edit}
        <LookStrip {s} {pack} {at} {onshow} bind:preview enabled={subtitles === 'on'} disabled={!!s.review?.saving || s.live.waits || !!s.edits.failed} />
      {/if}
      {#if captions}
        <SubtitleChoice value={subtitles} upright={captions.upright} lock={captions.lock} disabled={s.review?.saving || s.live.waits || !!s.edits.failed} onpick={chooseSubtitles} />
      {/if}
      {#if app.caps.draft}
      <details><summary>{msg('look.draft')}</summary><div class="draft">
      <label class="slider">
        <span>Background blur <b class="num">{blur.toFixed(2)}</b></span>
        <input type="range" min="0" max="1.5" step="0.05" bind:value={blur} />
      </label>
      <label class="slider">
        <span>Skin evening <b class="num">{skin.toFixed(2)}</b></span>
        <input type="range" min="0" max="0.8" step="0.05" bind:value={skin} />
      </label>
      <button class="btn sm" disabled={previewing} onclick={previewLook} title="Render a draft with these values">Preview draft</button></div></details>
      {/if}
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
  .shape.bare { border-top: 0; }
  .bar[hidden] { display: none !important; }
  .bar { flex: none; display: flex; align-items: center; gap: var(--s-3); flex-wrap: wrap; min-height: var(--h-md); padding: 0 var(--s-4); }
  .label-note { display: grid; place-items: center; color: var(--c-faint); }
  .bar input { flex: 1 1 10em; min-width: 0; height: var(--h-sm); padding: 0 var(--s-2); border: 0; background: transparent; color: var(--c-text); }
  .bar input::placeholder { color: var(--c-faint); }
  .bar input:focus-visible { outline: none; }
  .bar:focus-within { box-shadow: inset 0 -1px 0 var(--c-accent); }
  details { margin-left: auto; }
  details[open] { flex-basis: 100%; }
  summary { cursor: pointer; color: var(--c-muted); font-size: var(--fs-sm); }
  .draft { display: flex; gap: var(--s-4); flex-wrap: wrap; }
  .look { max-height: 31dvh; overflow: auto; display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-2) var(--s-4); padding: var(--s-2) var(--s-4); }
  .slider { display: flex; flex-direction: column; gap: var(--s-1); min-width: 200px; flex: 1; font-size: var(--fs-sm); color: var(--c-muted); }
  .slider b { color: var(--c-text); font-weight: 600; }
  input[type='range'] { accent-color: var(--c-accent); width: 100%; }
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
    .bar { height: auto; gap: var(--s-4); padding-top: var(--s-2); padding-bottom: var(--s-2); }
    .bar input { height: var(--h-touch); }
    .bar .kbd { display: none; }
    /* the native track is thin: the whole height takes the finger */
    .slider input { height: var(--h-touch); margin: 0; }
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
