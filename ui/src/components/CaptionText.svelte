<script lang="ts">
  // The words a caption shows, corrected in place (#1025). It changes the caption only, never the sound.
  import { vote, type Decision } from '../lib/reviewModel';
  import { readDraft, writeDraft } from '../lib/drafts';
  import type { Session } from '../lib/session.svelte';
  import type { CaptionEntry } from '../lib/types';
  import { similarCaptions, oneLine, withText } from '../lib/words';

  let { s, d, caption, captions = [] }: { captions?: CaptionEntry[]; s: Session; d: Decision; caption: CaptionEntry } = $props();

  const now = $derived(oneLine(s.changes.find((c) => c.id === caption.id)?.fb?.text ?? caption.text));
  const draft = $derived(s.key('caption') + '/' + caption.id + '/' + caption.rev);
  let typed = $state<string | null>(null);
  let empty = $state(false);
  $effect(() => { typed = readDraft<string>(draft); empty = false; });

  const others = $derived(similarCaptions(caption, typed ?? now, captions, s.changes));
  function correctAll() {
    const text = oneLine(typed ?? now);
    if (!text) return;
    s.edit((fb, changes) => ({
      fb, changes: others.reduce((out, x) => withText(out, x.c, x.text), withText(changes, caption, text)),
    }), caption.id);
    drop();
  }
  function keep() {
    if (typed === null) return;
    const text = oneLine(typed);
    if (!text) return void (empty = true);
    if (text !== now) s.edit((fb, changes) => ({ fb, changes: withText(changes, caption, text) }));
    drop();
  }
  function drop() {
    if (readDraft(draft) === typed) writeDraft(draft, null);
    typed = null;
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
    oninput={(e) => { typed = e.currentTarget.value; writeDraft(draft, typed); empty = false; }} onblur={keep} onkeydown={key}></textarea>
  {#if others.length && oneLine(typed ?? now)}
    <button class="btn sm" onpointerdown={e => e.preventDefault()} onclick={correctAll}>Apply to all {others.length + 1} similar captions</button>
  {/if}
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
