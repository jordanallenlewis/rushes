<script lang="ts">
  // The storyboard's questions, as messages of the agent at the bottom of the conversation: the choices are buttons,
  // and an answer in other words goes through the one message box ("Something else…"). What it does not ask, it says.
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { autonomy } from '../lib/autonomy.svelte';
  import { shouldAsk, type Answering } from '../lib/conversation';
  import { promiseOf, place, TITLE_MOST } from '../lib/storyboard';

  let { board, readOnly, note, onown }: { board: BoardSession; readOnly: boolean; note: (id: string, text: string) => void; onown: (target: Answering) => void } = $props();
  const parts = $derived(board.now?.parts.filter(p => p.keep) ?? []);
  const titles = $derived(board.doc && board.now ? promiseOf(board.doc, board.now.title).titles : []);
  let replies = $state<Record<string, string>>({});
  function opening(id: string) {
    const ranks = place(board.now!.parts, id, 0);
    board.edit(`Opened with “${board.names[id]}”`, Object.fromEntries(Object.entries(ranks).map(([key, rank]) => [`order/${key}`, { rank }])));
    replies.opening = board.names[id];
  }
  function title(value: string) {
    const clean = value.replace(/\s+/g, ' ').trim().slice(0, TITLE_MOST);
    if (!clean) return;
    board.edit(`Changed the title to “${clean}”`, { title: clean });
    replies.title = clean;
  }
  // hands-on asks about every part, one at a time: few things at once
  const keepAsk = $derived(autonomy.level === 'hands-on' && !readOnly ? parts.slice(1).find(p => !replies[p.id]) : undefined);
</script>

{#snippet choice(id: string, ask: string, options: string[], fallback: string, important: boolean, apply: (answer: string) => void, free: ((text: string) => void) | null)}
  {#if replies[id]}
    <div class="msg"><p>{ask} <span class="why">You chose {replies[id]}.</span></p></div>
  {:else if readOnly || !shouldAsk(autonomy.level, important)}
    {#if fallback}<div class="msg"><p>{fallback}</p></div>{/if}
  {:else}
    <div class="msg ask enter" data-testid="agent-question">
      <p>{ask}</p>
      <div class="acts">
        {#each options as option}<button class="btn sm" onclick={() => apply(option)}>{option}</button>{/each}
        {#if free}<button class="btn sm ghost" onclick={() => onown({ id, ask, send: free })}>Something else…</button>{/if}
      </div>
    </div>
  {/if}
{/snippet}

{#if board.now && board.doc}
  {#if parts.length > 1}
    {@render choice('opening', 'Which part should open the video?', parts.slice(0, 3).map(p => board.names[p.id]), 'I kept the opening with “' + board.names[parts[0].id] + '”.', true,
      v => opening(parts.find(p => board.names[p.id] === v)!.id), v => { note('opening', v); replies.opening = v; })}
  {/if}
  {@render choice('title', 'What should we call it?', [board.now.title, ...titles].filter(Boolean), 'I kept the title “' + board.now.title + '”.', false, title, title)}
  {#if keepAsk}
    {@const part = keepAsk}
    {@render choice(part.id, 'Keep “' + board.names[part.id] + '” in the story?', ['Keep it', 'Leave it out'], '', false, v => {
      replies[part.id] = v;
      if (v === 'Leave it out') board.edit('Removed “' + board.names[part.id] + '”', { [`beats/${part.id}/keep`]: { keep: false } });
    }, null)}
  {/if}
  {#each board.doc.questions as q, i}
    {@render choice('board-' + i, q.ask, ['Keep the plan', 'Revisit this'], 'I kept the proposed plan. ' + q.ask, !!q.beat, v => { replies['board-' + i] = v; note('board-' + i, v); }, v => { replies['board-' + i] = v; note('board-' + i, v); })}
  {/each}
  {#if board.refused}<div class="msg" role="alert"><p class="refused">{board.refused}</p></div>{/if}
{/if}

<style>
  .why { color: var(--c-muted); }
  .refused { color: var(--c-warning); }
  .acts .btn { height: auto; min-height: var(--h-xs); padding-block: var(--s-1); white-space: normal; text-align: left; }
</style>
