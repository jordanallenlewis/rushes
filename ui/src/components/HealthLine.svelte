<script lang="ts">
  // The run's notes, said by the agent as one message in the conversation: the newest in plain words, the others and
  // the technical details behind one quiet button.
  import type { RunView } from '../lib/runModel';
  let { notices }: { notices: RunView['notices'] } = $props();
  let open = $state(false);
  const plain = (text: string) => text.replace(/\bpiece (\d+)/gi, 'part $1 of the video').replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
  const sentence = (text: string) => (text ? text[0].toUpperCase() + text.slice(1) + (/[.!?]$/.test(text) ? '' : '.') : '');
  const newest = $derived([...notices].reverse());
</script>

{#if newest.length}
  <div class="msg note enter" data-testid="agent-notes">
    <p><span class="lead">A note.</span> {sentence(plain(newest[0].message))}</p>
    {#if newest.length > 1 || newest[0].fix}
      <div class="acts"><button class="btn sm ghost" aria-label={newest.length > 1 ? undefined : `Details: ${sentence(plain(newest[0].message))}`} aria-expanded={open} onclick={() => (open = !open)}>{newest.length > 1 ? `${newest.length - 1} more ${newest.length === 2 ? 'note' : 'notes'}` : 'Details'}</button></div>
    {/if}
    {#if open}
      <ul>
        {#each newest as notice (notice.stage + notice.message)}
          <li><b>{plain(notice.stage)}</b>: {plain(notice.message)}{#if notice.fix}<details class="more"><summary>Technical details</summary><code class="mono">{notice.fix}</code></details>{/if}</li>
        {/each}
      </ul>
    {/if}
  </div>
{/if}

<style>
  .lead { color: var(--c-muted); font-weight: 600; }
  ul { display: flex; flex-direction: column; gap: var(--s-3); margin: 0; padding: 0; list-style: none; color: var(--c-muted); font-size: var(--fs-sm); }
  b { color: var(--c-text); font-weight: 500; }
  code { display: block; margin-top: var(--s-2); overflow-wrap: anywhere; }
</style>
