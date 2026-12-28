<script lang="ts">
  // The words a caption shows, corrected in place (#1025). It changes the caption only, never the sound.
  import { vote, type Decision } from '../lib/reviewModel';
  import type { Session } from '../lib/session.svelte';
  import type { CaptionEntry } from '../lib/types';
  import { oneLine, withText } from '../lib/words';

  let { s, d, caption }: { s: Session; d: Decision; caption: CaptionEntry } = $props();

  const now = $derived(oneLine(s.changes.find((c) => c.id === caption.id)?.fb?.text ?? caption.text));
  let typed = $state<string | null>(null);
  let empty = $state(false);
  $effect(() => { void caption.id; typed = null; empty = false; });

  $effect(() => { s.finish.add(keep); return () => void s.finish.delete(keep); });

  function keep() {
    if (typed === null) return;
    const text = oneLine(typed);
    if (!text) return void (empty = true);
    typed = s.caption = null;
    empty = false;
    if (text !== now) s.edit((fb, changes) => ({ fb, changes: withText(changes, caption, text) }));
  }
  function drop() {
    typed = s.caption = null;
    empty = false;
  }
  function hide() {
    s.edit((fb, changes) => ({ fb: s.fb.votes[d.id]?.action === 'reject' ? fb : vote(fb, d, 'reject'), changes: changes.filter((c) => c.id !== d.id) }));
    drop();
  }
  function key(e: KeyboardEvent) {
    if (e.key === 'Enter') {
      e.preventDefault();
      keep();
    } else if (e.key === 'Escape') {
      e.stopPropagation();
      drop();
    }
  }
</script>

<div class="caption">
  <label class="label" for="caption-text">Caption</label>
  <textarea class="input" id="caption-text" rows="2" maxlength="300" value={typed ?? now} aria-invalid={empty} aria-describedby={empty ? 'caption-empty' : undefined}
    oninput={(e) => { typed = e.currentTarget.value; empty = false; s.caption = { of: { id: caption.id, rev: caption.rev, text: caption.text, t0: caption.t0, t1: caption.t1 }, text: typed }; }} onblur={keep} onkeydown={key}></textarea>
  {#if empty}
    <p id="caption-empty" role="alert">A caption needs words. You can hide it instead. <button class="btn sm" onclick={hide}>Hide caption</button><button class="btn sm" onclick={drop}>Keep it</button></p>
  {/if}
</div>

<style>
  .label { display: block; margin-bottom: var(--s-2); }
  textarea { display: block; width: 100%; height: auto; padding: var(--s-3) var(--s-4); resize: none; field-sizing: content; line-height: var(--lh-md); }
  p { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3); margin-top: var(--s-3); color: var(--c-warning); font-size: var(--fs-sm); }
  @media (pointer: coarse) { textarea { min-height: var(--h-touch); } p .btn { min-height: var(--h-touch); } }
</style>
