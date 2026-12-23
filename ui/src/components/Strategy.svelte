<script lang="ts">
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { autonomy } from '../lib/autonomy.svelte';
  import { shouldAsk } from '../lib/conversation';
  import { promiseOf, place, TITLE_MOST } from '../lib/storyboard';

  let { board, readOnly, note }: { board: BoardSession; readOnly: boolean; note: (id: string, text: string) => void } = $props();
  const parts = $derived(board.now?.parts.filter(p => p.keep) ?? []);
  const titles = $derived(board.doc && board.now ? promiseOf(board.doc, board.now.title).titles : []);
  let replies = $state<Record<string, string>>({});
  function opening(id: string) {
    const ranks = place(board.now!.parts, id, 0);
    board.edit(`Opened with “${board.names[id]}”`, Object.fromEntries(Object.entries(ranks).map(([key, rank]) => [`order/${key}`, { rank }])));
    replies.opening = board.names[id];
  }
  function title(value: string) {
    board.edit(`Changed the title to “${value}”`, { title: value });
    replies.title = value;
  }
</script>

{#snippet choice(id: string, ask: string, options: string[], fallback: string, important: boolean, apply: (answer: string) => void)}
  <div class="choice">
    {#if replies[id]}
      <p>{ask}</p><b>You chose {replies[id]}</b>
    {:else if readOnly || !shouldAsk(autonomy.level, important)}
      <p>{fallback}</p>
    {:else}
      <p>{ask}</p>
      <div class="options">
        {#each options as option}
          <button class="btn sm" onclick={() => apply(option)}>{option}</button>
        {/each}
      </div>
      <form onsubmit={e => {
        e.preventDefault();
        const value = String(new FormData(e.currentTarget).get('answer')).trim();
        if (!value) return;
        if (id === 'title') title(value);
        else { note(id, value); replies[id] = value; }
      }}>
        <input name="answer" aria-label={ask} placeholder={id === 'title' ? 'Your title' : 'Leave a direction'} maxlength={TITLE_MOST} />
        <button class="btn sm">Answer</button>
      </form>
    {/if}
  </div>
{/snippet}

{#if board.now && board.doc}
  {#if parts.length > 1}
    {@render choice('opening', 'Which part should open the video?', parts.slice(0,3).map(p => board.names[p.id]), 'I kept the opening with “' + board.names[parts[0].id] + '”.', true, v => opening(parts.find(p => board.names[p.id] === v)!.id))}
  {/if}
  {@render choice('title', 'What should we call it?', [board.now.title, ...titles].filter(Boolean), 'I kept the title “' + board.now.title + '”.', false, title)}
  {#if autonomy.level === 'hands-on' && !readOnly}
    {#each parts.slice(1) as part (part.id)}
      {@render choice(part.id, 'Keep “' + board.names[part.id] + '” in the story?', ['Keep it', 'Leave it out'], '', false, v => {
        replies[part.id] = v;
        if (v === 'Leave it out') board.edit('Removed “' + board.names[part.id] + '”', { [`beats/${part.id}/keep`]: { keep: false } });
      })}
    {/each}
  {/if}
  {#each board.doc.questions as q, i}
    {@render choice('board-' + i, q.ask, ['Keep the plan', 'Revisit this'], 'I kept the proposed plan. ' + q.ask, !!q.beat, v => { replies['board-'+i] = v; note('board-'+i, v); })}
  {/each}
  {#if board.refused}<p role="alert">{board.refused}</p>{/if}
  {#each board.operations as op (op.op)}
    {#if 'set' in op && op.say && op.set.some(c => /^(beats\/|order\/|title$)/.test(c.entry))}
      {@const off = board.state.undone.includes(op.op)}
      {@const lines = op.say.split('\n')}
      {#if lines.length > 1}<p class="you">{lines.slice(0,-1).join('\n')}</p>{/if}
      <div class="choice"><p>{lines.at(-1)}</p>
        <button class="btn sm" disabled={readOnly} onclick={() => off ? board.putBack(op.op) : board.undo(op.op)}>{off ? 'Put back' : 'Undo'}</button>
      </div>
    {/if}
  {/each}
{/if}

<style>
  .you { background: var(--c-accent-soft); align-self: flex-end; padding: var(--s-4); border-radius: var(--r-md); }
  .choice { border: 1px solid var(--c-line); border-radius: var(--r-sm); padding: var(--s-4); }
  .options, form { display: flex; gap: var(--s-2); margin-top: var(--s-3); flex-wrap: wrap; }
  .options button { height: auto; white-space: normal; text-align: left; }
  input { flex: 1; min-width: 0; }
</style>
