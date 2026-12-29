<script lang="ts">
  // One part of the video in words: what is heard, what is seen and why, and everything that can be done with it.
  import Icon from './Icon.svelte';
  import BeatPictures from './BeatPictures.svelte';
  import PluginChoice from './PluginChoice.svelte';
  import LargeWords from './LargeWords.svelte';
  import NumbersPanel from './NumbersPanel.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { laidOver, nameOf, seconds, seenLines, sourcesOf, step, tokens } from '../lib/storyboard';

  let { b, id, head = true, readOnly = false, onundo, onremove, onback, onmove, onstep, onfootage, onfind }: {
    b: BoardSession; id: string;
    readOnly?: boolean; onundo?: (op: string) => void;
    /** false: the row above says the title already (a phone). */
    head?: boolean;
    onremove: (id: string) => void; onback: (id: string) => void;
    onmove: (id: string, by: -1 | 1) => void;
    onstep: (id: string, side: 'start' | 'end', by: -1 | 1) => void;
    onfootage?: () => void;
    /** Look for free footage for this part (#1100). */
    onfind?: (id: string) => void;
  } = $props();
  const beat = $derived(b.beats.get(id)!);
  const part = $derived(b.now!.parts.find((p) => p.id === id)!);
  const count = $derived(b.now!.parts.filter((p) => p.keep).length);
  const said = $derived(b.answer!.words[id]);
  const words = $derived(part.cut ? tokens(b.doc!, beat, said, part) : []);
  const laid = $derived(part.keep ? laidOver(beat, part).length : 0);
  /** The pictures have rows of their own below. */
  const seen = $derived.by(() => { const all = seenLines(beat, b.now!.title); return laid ? { missing: false, lines: all.lines.slice(laid) } : all; });
  const unit = $derived(said?.words.length ? 'one word' : 'half a second');
  const asks = $derived(b.doc!.questions.filter((q) => b.doc!.beats[q.beat - 1]?.id === id && part.keep));
  const can = (side: 'start' | 'end', by: number) => step(beat, said, part, side, by) !== null;
  const chosen = $derived(Object.hasOwn(b.entries, `beats/${id}/seen`));
  const sources = $derived(sourcesOf(beat, b.answer?.files ?? {}));
  let touched = $state(false);
</script>

<div class="panel-body">
  {#if head}
    <header>
      <h2>{nameOf(beat)}</h2>
      <p class="muted num">{#if part.keep}Part {part.n} of {count}, {seconds(part.s)}{:else}Not in the video, {seconds(part.s)}{/if}</p>
    </header>
  {/if}
  <dl>
    {#if beat.heard.text}
      <div><dt>Heard</dt>
        <dd class="heard">{#if words.length}{#each words as w (w.t0)}<span class:cut={w.out}>{w.text}</span>{' '}{/each}{:else}{beat.heard.text}{/if}</dd></div>
    {:else}
      <div><dt>Heard</dt><dd class="muted">Nobody speaks here</dd></div>
    {/if}
    {#if beat.seen || part.keep}
      <div><dt>Seen</dt>
        <dd>
          {#each seen.lines as line, i (i)}
            {#if seen.missing && i === 0}<p class="need"><Icon name="flag" size={14} /><span><b>Missing shot.</b> {line}</span></p>
            {:else}<p class:muted={i > 0 || laid > 0}>{line}</p>{/if}
          {/each}
          {#if part.keep}
            {#key id}<PluginChoice {b} {id} {readOnly} {onundo} />{/key}
            <BeatPictures {b} {id} />
          {/if}
          {#each sources as s (s.page)}
            <p class="muted by">By {s.maker}, {#if s.url}<a href={s.url} target="_blank" rel="noopener noreferrer">{s.terms}</a>{:else}{s.terms}{/if}, <a href={s.page} target="_blank" rel="noopener noreferrer">its page</a>{#if s.credit}. The description credits it.{/if}</p>
          {/each}
          {#if asks.length && onfootage}
            <p class="ask"><span>Do you have it, or can you film it?</span><button class="btn sm" onclick={onfootage}><Icon name="upload" size={14} />Add footage</button></p>
          {/if}
          {#if part.keep && onfind}
            <p class="find"><button class="btn sm" onclick={() => onfind(id)}><Icon name="search" size={14} />Find footage</button>
              {#if chosen}<button class="btn sm ghost" onclick={() => b.edit(`“${nameOf(beat)}” shows the proposed picture`, { [`beats/${id}/seen`]: undefined })}>Take it off</button>{/if}</p>
          {/if}
        </dd></div>
    {/if}
    {#if part.keep}<LargeWords {b} {id} /><NumbersPanel {b} {id} />{/if}
    <div><dt>{part.keep || beat.title ? 'Why' : 'Why it is out'}</dt><dd>{beat.why ? beat.why[0].toUpperCase() + beat.why.slice(1) : b.busy ? 'Rushes is still thinking about this one' : 'Picked by simple rules, without a reason'}</dd></div>
  </dl>

  {#if part.keep}
    <!-- the Earlier / Later pairs show when the hand is on the part (hover, focus, a touch); the keys work always -->
    <div class="tools">
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div class="steps" class:touched onpointerdown={(e) => { if (e.pointerType === 'touch') touched = true; }}>
      {#each [['start', 'Start'], ['end', 'End']] as const as [side, label] (side)}
        <div class="stepper" role="group" aria-label={label}>
          <span>{label}</span>
          <button class="btn" aria-label="{label} {unit} earlier" title="{label} {unit} earlier" disabled={!can(side, -1)} onclick={() => onstep(id, side, -1)}>Earlier</button>
          <button class="btn" aria-label="{label} {unit} later" title="{label} {unit} later" disabled={!can(side, 1)} onclick={() => onstep(id, side, 1)}>Later</button>
        </div>
      {/each}
      <div class="stepper" role="group" aria-label="Place in the video">
        <span>Place</span>
        <button class="btn" aria-label="Move before the part in front" title="Swap with the part before it" data-command="board.earlier" disabled={part.n === 1} onclick={() => onmove(id, -1)}>Earlier</button>
        <button class="btn" aria-label="Move after the next part" title="Swap with the part after it" data-command="board.later" disabled={part.n === count} onclick={() => onmove(id, 1)}>Later</button>
      </div>
      </div>
      <button class="btn remove" data-command="board.remove" disabled={count < 2} onclick={() => onremove(id)}><Icon name="trash" />Remove</button>
    </div>
  {:else}
    <div class="tools"><button class="btn remove" data-command="board.remove" onclick={() => onback(id)}><Icon name="plus" />Bring back</button></div>
  {/if}
</div>

<style>
  .panel-body { display: flex; flex-direction: column; gap: var(--s-8); }
  header { display: flex; flex-direction: column; gap: var(--s-1); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); }
  dl { display: flex; flex-direction: column; gap: var(--s-7); margin: 0; }
  dt { margin-bottom: var(--s-1); color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  dd { display: flex; flex-direction: column; gap: var(--s-2); margin: 0; font-size: var(--fs-lg); line-height: var(--lh-xl); font-weight: var(--fw-md); text-wrap: pretty; }
  dd.heard { display: block; }
  .cut { color: var(--c-faint); text-decoration: line-through; text-decoration-color: var(--c-line-strong); }
  .need { display: flex; gap: var(--s-4); }
  .need :global(svg) { flex: none; margin-top: var(--s-2); color: var(--c-warning); }
  .ask { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); margin-top: var(--s-2); color: var(--c-muted); font-size: var(--fs-md); }
  .by { overflow-wrap: anywhere; font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .by a { color: inherit; text-underline-offset: 2px; }
  .find { display: flex; flex-wrap: wrap; gap: var(--s-3); margin-top: var(--s-2); }
  .tools, .steps { display: flex; flex-direction: column; gap: var(--s-2); }
  .steps { opacity: 0; transition: opacity var(--m-fast) var(--ease); }
  .panel-body:hover .steps, .steps:focus-within, .steps.touched { opacity: 1; }
  /* a touch screen has no hover: the part was touched to be chosen, so its buttons are there */
  @media (hover: none) { .steps { opacity: 1; } }
  .stepper { display: grid; grid-template-columns: 56px 1fr 1fr; align-items: center; gap: var(--s-2); min-height: var(--h-md); }
  .stepper span { color: var(--c-muted); }
  .remove { align-self: stretch; height: var(--h-md); margin-top: var(--s-4); }
</style>
