<script lang="ts">
  // The words of the selected piece or caption (#1061). A click takes one out of the video or puts it back; dragging over
  // several, or a Shift-click, does the same to all of them. One tab stop: the arrow keys walk along the words, with
  // Shift they mark several, and Space or Enter switches them.
  import type { ReviewPack } from '../lib/types';
  import type { Session } from '../lib/session.svelte';
  import { about, inCaptions, onlyCaptions, setWords, wordsOf, type ShownWord } from '../lib/words';
  import type { Decision } from '../lib/reviewModel';
  import Icon from './Icon.svelte';

  let { s, pack, d, onhear }: { s: Session; pack: ReviewPack | null; d: Decision; onhear?: (t: number) => void } = $props();

  const words = $derived(wordsOf(pack, d, s.changes));
  let at = $state(0); // the word the keys are on
  let from = $state(0); // where a range starts
  let last = $state<string | null>(null); // the word the line below speaks of
  let drag = $state(false);
  const told = $derived(words.find((x) => x.w.ref === last) ?? null);
  const lo = $derived(Math.min(from, at)), hi = $derived(Math.max(from, at));
  $effect(() => { void d.id; at = from = 0; last = null; drag = false; });

  let row: HTMLElement | undefined = $state();
  function put(list: ShownWord[], out: boolean, closer = false) {
    if (list.length) s.edit((fb, changes) => ({ fb, changes: setWords(changes, list, out, closer) }));
  }
  /** Switch the marked words together, as the first of them; or as the word a click just switched, up to a Shift-click. */
  function toggle(on = false) {
    const list = words.slice(lo, hi + 1);
    put(list, on && from !== at && words[from].w.ref === last ? words[from].out : !list[0].out);
    last = words[at].w.ref;
    from = at;
  }
  function down(e: PointerEvent, i: number) {
    if (e.button !== 0) return;
    if (!e.shiftKey) from = i;
    at = i;
    drag = !e.shiftKey && e.pointerType !== 'touch'; // a finger scrolls the panel; a tap still takes one word
  }
  function up() {
    if (!drag) return;
    drag = false;
    if (from === at) return;
    toggle();
    row?.querySelectorAll('button')[at]?.focus(); // the keys go on from the last word
  }
  // a drag over several words ends on another button than it began on, so the browser makes no click of it
  function click(e: MouseEvent, i: number) {
    at = i;
    toggle(e.shiftKey);
  }
  function key(e: KeyboardEvent) {
    if (e.key === ' ') return e.stopPropagation(); // it switches the word, it does not play the video
    const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: words.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    e.stopPropagation();
    at = Math.min(words.length - 1, Math.max(0, to));
    if (!e.shiftKey) from = at;
    row?.querySelectorAll('button')[at]?.focus();
  }
  const warned = $derived(told && told.waits && told.out && told.w.tight ? told : null); // the cut may be heard
  const captionOnly = $derived(warned && pack ? onlyCaptions(pack, s.changes, warned) : null);
  const unwritten = $derived(!!warned && !!pack && !inCaptions(pack, s.changes, warned));
</script>

<svelte:window onpointerup={up} onpointercancel={() => (drag = false)} />

{#if words.length}
  <div class="words">
    <span class="label" id="words-of">{d.kind === 'caption' ? 'Words in the video' : 'Words'}</span>
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div class="row" role="group" aria-labelledby="words-of" bind:this={row} onkeydown={key}>
      {#each words as x, i (i)}
        <button
          class:out={x.out} class:waits={x.waits} class:marked={i >= lo && i <= hi && lo !== hi}
          tabindex={i === Math.min(at, words.length - 1) ? 0 : -1} aria-pressed={!x.out}
          title={x.out ? 'Put it back' : 'Take it out'} onpointerdown={(e) => down(e, i)} onpointerenter={() => { if (drag) at = i; }}
          onfocus={() => { if (!drag && i !== at) at = from = i; }}
          onclick={(e) => click(e, i)}>{x.w.text}</button>
      {/each}
    </div>
    <p class="told" role="status">
      {told ? about(told, pack) : 'Click a word to take it out or put it back.'}{unwritten ? ' The captions leave it out already.' : ''}
      {#if told && !told.waits && told.w.rest}<button class="btn sm" onclick={() => put([told], true, true)}>Cut it closer</button>{/if}
      {#if captionOnly}<button class="btn sm" onclick={() => { const to = captionOnly; if (to) s.edit((fb) => ({ fb, changes: to })); }}>Only out of the captions</button>{/if}
      {#if told && onhear}<button class="btn sm" onclick={() => onhear(told.t)}><Icon name="play" size={12} />Listen</button>{/if}
    </p>
  </div>
{/if}

<style>
  .label { display: block; margin-bottom: var(--s-2); }
  .row { display: flex; flex-wrap: wrap; gap: var(--s-1) 0; margin-inline: calc(-1 * var(--s-2)); user-select: none; }
  .row button { padding: var(--s-1) var(--s-2); border: 0; border-radius: var(--r-xs); background: transparent; color: var(--c-text); font: inherit; line-height: var(--lh-md); cursor: pointer; }
  .row button:hover, .row button.marked { background: var(--c-hover); }
  .row button.out { color: var(--c-muted); text-decoration: line-through; }
  .row button.waits { box-shadow: inset 0 0 0 1px var(--c-line-strong); }
  .told { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3); margin-top: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  @media (pointer: coarse) {
    .row button { min-width: var(--h-touch); min-height: var(--h-touch); }
    .told .btn { min-height: var(--h-touch); }
  }
</style>
