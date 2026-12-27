<script lang="ts">
  import { setWords, wordsOf, type ShownWord } from '../lib/words';
  import type { Session } from '../lib/session.svelte';
  import type { ReviewPack } from '../lib/types';
  import type { Decision } from '../lib/reviewModel';

  let { s, pack, parts, onseek }: { s: Session; pack: ReviewPack; parts: Decision[]; onseek: (t: number) => void } = $props();
  let text: HTMLDivElement;
  let selected = $state.raw<ShownWord[]>([]);
  const words = $derived(parts.flatMap(d => wordsOf(pack, d, s.changes)));
  function read() {
    const selection = document.getSelection();
    if (!selection?.rangeCount || selection.isCollapsed || !text?.contains(selection.anchorNode) || !text.contains(selection.focusNode)) {
      selected = [];
      return;
    }
    const range = selection.getRangeAt(0);
    selected = [...text.querySelectorAll('span')].flatMap((span, i) =>
      range.intersectsNode(span) &&
      !(range.startContainer === span.firstChild && range.startOffset === span.textContent?.length) &&
      !(range.endContainer === span.firstChild && !range.endOffset) ? [words[i]] : []);
  }
  function cut(out: boolean) {
    const first = selected[0];
    if (!first) return;
    s.edit((fb, changes) => ({ fb, changes: setWords(changes, selected.filter(x => x.out !== out), out) }), first.cut.id);
    onseek(first.t);
    document.getSelection()?.removeAllRanges();
    selected = [];
  }
  function key(e: KeyboardEvent) {
    if (selected.length && (e.key === 'Delete' || e.key === 'Backspace')) {
      e.preventDefault();
      cut(true);
    }
  }
</script>

<svelte:document onselectionchange={read} />
<svelte:window onkeydown={key} />
<div class="transcript">
  <div class="actions">
    {#if selected.some(x => !x.out)}<button class="btn" onpointerdown={e => e.preventDefault()} onclick={() => cut(true)}>Cut selection</button>{/if}
    {#if selected.some(x => x.out)}<button class="btn" onpointerdown={e => e.preventDefault()} onclick={() => cut(false)}>Restore selection</button>{/if}
    {#if !selected.length}Select words to cut or restore them.{/if}
  </div>
  <div class="text" bind:this={text}>{#each words as x}<span class:out={x.out}>{x.w.text}</span>{' '}{/each}</div>
</div>

<style>
  .transcript { padding: 0 var(--s-5) var(--s-5); overflow: auto; }
  .actions { position: sticky; top: 0; padding-block: var(--s-3); background: var(--c-surface); color: var(--c-muted); }
  .text { line-height: 1.8; user-select: text; cursor: text; white-space: pre-wrap; }
  .out { color: var(--c-muted); text-decoration: line-through; }
  @media (pointer: coarse) { .btn { min-height: var(--h-touch); } }
</style>
