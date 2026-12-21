<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { appendPair, sayBody, statusWord } from '../lib/thread';
  import type { ThreadMessage } from '../lib/types';
  import Icon from './Icon.svelte';

  // The take's steering thread (#40): what you said about the edit and what Rushes did with it, read back from
  // <take>/thread.json (so a reload or a restarted serve shows the same thread). Sending applies the message as a
  // normal edit and starts the run it needs with your own sign-off choice (the autonomy dial).
  let {
    take,
    profile,
    at = null,
    selected = null,
    onrun,
  }: { take: string; profile: string; at?: number | null; selected?: string | null; onrun?: () => void } = $props();

  let messages = $state<ThreadMessage[]>([]);
  let phase = $state<'loading' | 'ready' | 'error'>('loading');
  let problem = $state('');
  let text = $state('');
  let sending = $state(false);
  let list = $state<HTMLOListElement | null>(null);

  async function load() {
    phase = 'loading';
    try {
      messages = (await app.client.thread(take)).messages;
      phase = 'ready';
    } catch (e) {
      problem = e instanceof Error ? e.message : String(e);
      phase = 'error';
    }
  }
  $effect(() => { void take; void load(); });
  $effect(() => { void messages.length; list?.lastElementChild?.scrollIntoView?.({ block: 'nearest' }); });

  async function send() {
    const clean = text.trim();
    if (!clean || sending) return;
    sending = true;
    try {
      const said = await app.client.say(take, sayBody(clean, at, selected, runRequestFor(profile, autonomy.level, app.caps.signoff)));
      messages = appendPair(messages, said.message, said.reply);
      text = '';
      if (said.run) onrun?.();
    } catch (e) {
      app.error(e, 'Could not send the message');
    } finally {
      sending = false;
    }
  }
</script>

<section class="thread" aria-label="Thread">
  <h3 class="label">Thread</h3>
  {#if phase === 'loading'}
    <p class="quiet" role="status">Loading the thread…</p>
  {:else if phase === 'error'}
    <div class="err" role="alert"><p>Could not load the thread: {problem}</p><button class="btn sm" onclick={load}>Try again</button></div>
  {:else if !messages.length}
    <p class="quiet">Say what to change, in plain words: “remove this”, “no music”, “captions at the top”. Rushes applies it and re-runs only what it touches.</p>
  {:else}
    <ol class="msgs" bind:this={list} aria-live="polite">
      {#each messages as m (m.id)}
        <li class={m.from} data-testid="thread-message">
          <p>{m.text}</p>
          {#if m.from === 'rushes' && statusWord(m)}<small class:noted={m.status === 'noted'}>{statusWord(m)}{#if m.decisions?.length} · <span class="mono">{m.decisions.join(', ')}</span>{/if}</small>{/if}
        </li>
      {/each}
    </ol>
  {/if}
  <form class="say" onsubmit={(e) => (e.preventDefault(), void send())}>
    <input bind:value={text} aria-label="Message to Rushes" placeholder={selected ? 'About the selected decision…' : 'About the playhead or the whole video…'} disabled={sending} />
    <button class="btn sm" aria-label="Send" disabled={!text.trim() || sending || phase === 'loading'}><Icon name="send" size={12} />Send</button>
  </form>
</section>

<style>
  .thread { display: flex; flex-direction: column; gap: var(--s-4); }
  .thread h3 { margin: 8px 0 0; }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); }
  .err { display: flex; flex-direction: column; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  .msgs { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-4); max-height: 320px; overflow: auto; }
  .msgs li { padding: var(--s-4); border-radius: var(--r-sm); border: 1px solid var(--c-line); font-size: var(--fs-sm); }
  .msgs li.you { background: var(--c-raised); align-self: flex-end; max-width: 90%; }
  .msgs li.rushes { align-self: flex-start; max-width: 95%; }
  .msgs small { display: block; margin-top: var(--s-2); color: var(--c-faint); }
  .msgs small.noted { color: var(--c-warning); }
  .say { display: flex; gap: var(--s-2); }
  .say input { flex: 1; min-width: 0; }
  @media (pointer: coarse) { .say .btn { min-height: 44px; } }
</style>
