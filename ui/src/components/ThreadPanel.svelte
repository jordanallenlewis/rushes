<script lang="ts">
  import { untrack, type Snippet } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { appendPair, sayBody } from '../lib/thread';
  import { estimate, nextTurn, plain, question, timeline, type Pending } from '../lib/conversation';
  import { cost } from '../lib/remedies';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { DecisionGroup } from '../lib/decisionGroups';
  import type { ThreadMessage } from '../lib/types';
  import { place, step as wordStep, TITLE_MOST } from '../lib/storyboard';
  import Icon from './Icon.svelte';

  let { take, profile, s, active = false, readOnly = false, onrun, step, children, current }: {
    take: string; profile: string; s?: Session; active?: boolean; readOnly?: boolean;
    onrun?: () => void | Promise<void>; step?: Snippet<[DecisionGroup]>; children?: Snippet; current?: Snippet;
  } = $props();
  const enabled = $derived(!s || !!app.caps.thread);
  let messages = $state<ThreadMessage[]>([]);
  let phase = $state<'loading' | 'ready' | 'error'>('loading');
  let problem = $state('');
  let text = $state('');
  let intent = $state<'auto' | 'ask' | 'change'>('auto');
  let queue = $state<Pending[]>([]);
  let sending = $state(false);
  let failed = $state(false);
  let minutes = $state(0);
  let scroll = $state<HTMLElement>();
  let content = $state<HTMLElement>();
  let following = true;
  let noService = $state(false);
  const rows = $derived(timeline(s?.agent.decisions ?? [], messages));
  const afterSteps = $derived(rows.reduce((last, row, i) => 'group' in row ? i : last, -1));
  const seconds = $derived(s ? estimate(s.run, s.lastSecs) : 0);
  const point = $derived(s?.point);
  const board = $derived(s?.board);
  const pending = $derived(nextTurn(queue, active || !!board?.busy, sending || phase !== 'ready' || failed));


  async function load() {
    if (!enabled) return;
    phase = 'loading';
    try {
      messages = (await app.client.thread(take)).messages;
      phase = 'ready';
    } catch (e) {
      problem = e instanceof Error ? e.message : String(e);
      phase = 'error';
    }
  }
  $effect(() => { void take; void enabled; untrack(() => void load()); });
  $effect(() => {
    if (s && enabled && app.caps.ai_services) void app.client.aiServices(profile).then(data => {
      noService = data.none.in_use || (data.provider === 'auto' && !data.local.in_use && !data.routing?.available.length);
    }).catch(() => {});
  });
  $effect(() => {
    const box = scroll;
    if (!box || !content || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => { if (following) box.scrollTop = box.scrollHeight; });
    observer.observe(content);
    observer.observe(box);
    return () => observer.disconnect();
  });

  // A board part lives only in the sketch. Never resolve it against an unrelated rendered cut.
  function changeBoard(clean: string, turn: Pending): boolean {
    if (!board?.now || readOnly || board.busy) return false;
    const point = turn.point;
    const title = clean.match(/^(?:change (?:the )?title to|title:|call it)\s+(.+)$/i)?.[1];
    const part = board.now.parts.find(p => p.id === point?.part);
    const kept = board.now.parts.filter(p => p.keep);
    const name = point?.label || 'this part';
    function edit(description: string, values: Record<string, unknown>) {
      board?.edit((clean + '\n' + description).slice(0, 200), values);
    }
    if (title && title.length <= TITLE_MOST) edit(`Changed the title to “${title}”`, { title });
    else if (part && /^(remove|drop|cut) (this|it|this part)[.!]?$/i.test(clean) && part.keep && kept.length > 1)
      edit(`Removed “${name}”`, { [`beats/${part.id}/keep`]: { keep: false } });
    else if (part && /^(restore this|bring it back|put this back)[.!]?$/i.test(clean) && !part.keep)
      edit(`Restored “${name}”`, { [`beats/${part.id}/keep`]: { keep: true } });
    else if (part?.keep && /^(shorten (this|it|this part)|make (this|it|this part) shorter)[.!]?$/i.test(clean)) {
      const beat = board.beats.get(part.id);
      if (!beat) return false;
      const end = wordStep(beat, board.answer?.words[part.id], part, 'end', -1);
      if (end == null) return false;
      edit(`Shortened “${name}” by one word`, { [`beats/${part.id}/end`]: { t1: end } });
    }
    else if (part?.keep && /^(start with this|move (this|it) (first|earlier|later|last))[.!]?$/i.test(clean)) {
      const i = kept.indexOf(part);
      const to = /later/i.test(clean) ? i+1 : /earlier/i.test(clean) ? i-1 : /last/i.test(clean) ? kept.length-1 : 0;
      if (!kept[to] || i === to) return false;
      edit(`Moved “${name}” to place ${to+1}`, Object.fromEntries(Object.entries(place(board.now.parts, part.id, to)).map(([id, rank]) => [`order/${id}`, { rank }])));
    } else return false;
    return true;
  }

  function submit() {
    const clean = text.trim();
    if (!clean || readOnly) return;
    const mode = intent !== 'auto' ? intent : question(clean) ? 'ask' : 'change';
    intent = 'auto';
    const reference = board && mode === 'ask' ? { at: point?.at ?? 0, id: 'board:' + (point?.part ?? '') } : point ?? null;
    queue.push({ text: clean, point: reference, mode });
    text = '';
    if (s) s.point = null;
  }

  $effect(() => {
    const turn = pending;
    if (turn && !minutes) untrack(() => void deliver(turn));
  });

  async function deliver(turn: Pending, confirmed = false) {
    sending = true;
    const run = runRequestFor(profile, autonomy.level, app.caps.signoff);
    const body = sayBody(turn.text, turn.point?.at ?? null, turn.point?.id ?? null, run);
    try {
      if (turn.mode === 'change') {
        if (changeBoard(turn.text, turn)) {
          queue.shift();
          return;
        }
        if (turn.point?.part) {
          app.toast('info', 'Select a part and try “move this earlier”, “remove this” or “restore this”.');
          queue.shift();
          if (!text) text = turn.text;
          return;
        }
        if (!confirmed && seconds >= 60 && s) {
          // Only count the steps downstream of a known change. Unknown directions
          // use the last whole run as an upper estimate, before any write.
          const parsed = await app.client.parseDirection(take, profile, { text: body.text, at: body.at, id: body.id }).catch(() => null);
          const stages = parsed?.changes.map(c => c.stage) ?? [];
          const duration = stages.length === 1 && stages[0] ? cost(stages[0], s.run, s.lastSecs) ?? seconds : seconds;
          if (duration >= 60) {
            minutes = Math.ceil(duration / 60);
            return;
          }
        }
      }
      const said = await app.client.say(take, { ...body, mode: turn.mode, undo: turn.undo });
      messages = appendPair(messages, said.message, said.reply);
      if (turn.undo) messages = messages.map(m => m.id === turn.undo ? { ...m, undoable: false } : m);
      queue.shift();
      if (said.run) await onrun?.();
      if (turn.mode !== 'ask') await s?.loadFeedback();
    } catch {
      failed = true;
      app.toast('info', 'Could not send the message. Check the current edit and try again.');
    } finally { sending = false; }
  }
</script>

<div class="scroll" bind:this={scroll} onscroll={() => { if (scroll?.clientHeight) following = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 32; }}>
  <div class="log" aria-label="Thread" role="log" aria-live="polite" bind:this={content}>
    {#if enabled && phase === 'loading'}
      <p class="muted">Loading messages…</p>
    {:else if phase === 'error'}
      <div role="alert">Could not load messages. <details><summary>Details</summary>{problem}</details><button class="btn sm" onclick={load}>Try again</button></div>
    {:else if !rows.length}
      <p class="muted">Say what to change, or ask about the edit.</p>
    {/if}
    {#if afterSteps === -1}{@render children?.()}{/if}
    {#each rows as row, index (row.key)}
      {#if 'group' in row}
        {@render step?.(row.group)}
        {#if index === afterSteps}{@render children?.()}{/if}
      {:else}
        {@const m = row.message}
        <div class:you={m.from === 'you'} class:card={m.status === 'applied'} data-testid="thread-message">
          <p>{m.from === 'you' ? m.text : m.status === 'noted' ? 'Noted for review. Nothing changed.' : plain(m.text)}</p>
          {#if m.status === 'noted'}<small>Not applied · kept as a note</small>{/if}
          {#if m.status === 'unchanged'}<small>Already so</small>{/if}
          {#if m.undoable && !readOnly}
            <button class="btn sm" disabled={queue.some(q => q.undo === m.id)} onclick={() => queue.push({ mode: 'undo', undo: m.id, text: 'Undo', point: null })}><Icon name="undo" />Undo</button>
          {/if}
          {#if m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
            <details><summary>Details</summary>{m.text} {m.decisions?.join(', ')}
              {#if m.status === 'applied'}<small>Applied{m.rerun_from ? ' · re-runs from ' + m.rerun_from : ''}</small>{/if}
            </details>
          {/if}
        </div>
      {/if}
    {/each}
    {#each queue as q, i}
      <div class="you">{q.text}<small>{!i && sending ? 'Reading…' : active || board?.busy ? 'Queued · I’ll read this when the run ends.' : 'Queued'}</small></div>
    {/each}
    {#if failed || minutes}
      <div class="card">
        <p>{failed ? 'Could not send. Try again when the project is free.' : `Updating the video could take about ${minutes} min. Make this change?`}</p>
        <button class="btn sm" onclick={() => { if (failed) failed = false; else if (pending) { minutes = 0; void deliver(pending, true); } }}>{failed ? 'Try again' : 'Make change'}</button>
        <button class="btn sm" onclick={() => { queue.shift(); failed = false; minutes = 0; }}>Cancel</button>
      </div>
    {/if}
  </div>
</div>
{@render current?.()}
{#if enabled}
  <form onsubmit={e => { e.preventDefault(); submit(); }}>
    {#if readOnly}<small>Choose an installed profile to send messages.</small>{/if}
    {#if noService}<small>Choose a service in Settings for questions.</small>{/if}
    {#if point}<button class="btn sm chip" type="button" aria-label="Remove reference to {point.label ?? fmtTime(point.at)}" onclick={() => { if (s) s.point = null; }}>About {point.label ?? fmtTime(point.at)} ×</button>{/if}
    <textarea bind:value={text} rows="2" maxlength="2000" aria-label="Message to Rushes" placeholder="Ask or say what to change" onkeydown={e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
    }}></textarea>
    {#if active}<small>Read after this run</small>{/if}
    <div class="send">
      <select aria-label="Message type" bind:value={intent}>
        <option value="auto">{text.trim() ? (question(text) ? 'Auto · Ask' : 'Auto · Change') : 'Auto'}</option>
        <option value="ask">Ask</option>
        <option value="change">Change</option>
      </select>
      <button class="btn sm" disabled={!text.trim() || readOnly}><Icon name="send" size={14} />Send</button>
    </div>
  </form>
{/if}

<style>
  .scroll { flex: 1; min-height: 0; overflow: auto; overscroll-behavior: contain; }
  .log { display: flex; flex-direction: column; gap: var(--s-5); padding: var(--s-5); overflow-wrap: anywhere; }
  .you, .card { padding: var(--s-4); border-radius: var(--r-md); }
  .you { background: var(--c-accent-soft); align-self: flex-end; max-width: 90%; white-space: pre-wrap; }
  .card { border: 1px solid var(--c-line); }
  .card button { margin-top: var(--s-3); }
  small, details { display: block; color: var(--c-muted); font-size: var(--fs-sm); }
  summary { cursor: pointer; }
  form { margin: var(--s-4); padding: var(--s-3); border: 1px solid var(--c-line-strong); border-radius: var(--r-md); }
  form:focus-within { border-color: var(--c-accent); }
  textarea { display: block; width: 100%; resize: vertical; max-height: 20dvh; color: inherit; background: transparent; border: 0; font: inherit; }
  .send select { font-size: var(--fs-sm); color: var(--c-muted); border: 0; }
  .send { display: flex; align-items: center; justify-content: space-between; }
  .chip { max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
  @media (pointer: coarse) { button { min-height: 44px; } }
</style>
