<script lang="ts">
  // The versions Rushes made, and every change to the storyboard, newest first. Each can be undone and put back on its own, in any order.
  import { flip } from 'svelte/animate';
  import Icon from './Icon.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { reasons } from '../lib/editLog';
  import { reducedMotion } from '../lib/motion';
  import { clock, listed, partOf } from '../lib/storyboard';
  let { b, onundo, onback }: { b: BoardSession; onundo: (op: string) => void; onback: (op: string) => void } = $props();
  const rows = $derived.by(() => {
    const off = new Set(b.state.undone);
    const edits = b.operations.filter(listed);
    const say = Object.fromEntries(edits.map((r) => [r.op, r.say!]));
    return edits.reverse().map((r) => {
      const undone = off.has(r.op);
      const part = partOf(r);
      const gone = !!part && !b.beats.has(part);
      return { op: r.op, say: r.say!, at: r.at, undone, why: undone ? [] : gone ? ['This part is not in the storyboard you see now.'] : reasons(b.state, r.op, b.names, say) };
    });
  });
  const when = (at: string) => {
    const d = new Date(at);
    const today = d.toDateString() === new Date().toDateString();
    return d.toLocaleString([], today ? { hour: '2-digit', minute: '2-digit' } : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  };
</script>

{#if b.versions.length > 1}
  <section aria-labelledby="board-versions">
    <h3 id="board-versions">Versions</h3>
    <ol>
      {#each b.versions as v, i (i)}
        <li>
          <div><p>{v.say || v.title}</p><small class="num"><time datetime={v.at}>{when(v.at)}</time>, {clock(v.seconds)}&nbsp;long, {v.parts}&nbsp;{v.parts === 1 ? 'part' : 'parts'}</small></div>
          {#if v.rev === b.answer?.rev}<span class="here"><Icon name="check" size={14} />You see this one</span>
          {:else}<button class="btn sm" aria-label="Open: {v.say || v.title}" onclick={() => b.openVersion(v)}>Open</button>{/if}
        </li>
      {/each}
    </ol>
    {#if b.answer?.how?.length}<p class="why">{b.answer.how.join(' ')}</p>{/if}
  </section>
  <h3>Changes</h3>
{/if}
{#if rows.length}
  <ol>
    {#each rows as r (r.op)}
      <li class="enter" class:undone={r.undone} animate:flip={{ duration: reducedMotion() ? 0 : 180 }}>
        <div><p>{r.say}</p>{#each r.why as line (line)}<p class="why">{line}</p>{/each}<time datetime={r.at}>{r.undone ? 'Undone' : when(r.at)}</time></div>
        {#if r.undone}<button class="btn sm" aria-label="Put back: {r.say}" onclick={() => onback(r.op)}>Put back</button>
        {:else}<button class="btn sm ghost" aria-label="Undo: {r.say}" onclick={() => onundo(r.op)}>Undo</button>{/if}
      </li>
    {/each}
  </ol>
{:else}<p class="muted">Nothing changed yet. Every change you make shows here, and each one can be undone on its own.</p>{/if}

<style>
  ol { display: flex; flex-direction: column; margin: 0; padding: 0; list-style: none; }
  li { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s-5); padding: var(--s-5) 0; }
  li + li { border-top: 1px solid var(--c-line); }
  section { margin-bottom: var(--s-6); }
  .here { display: inline-flex; align-items: center; gap: var(--s-2); flex: none; min-height: var(--h-xs); color: var(--c-muted); font-size: var(--fs-sm); }
  .undone p { color: var(--c-faint); text-decoration: line-through; text-decoration-color: var(--c-line-strong); }
  .why, time, small { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
</style>
