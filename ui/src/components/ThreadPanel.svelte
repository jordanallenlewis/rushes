<script lang="ts" generics="T extends { key: string; time: number }">
  // The conversation with the agent: one log, newest at the bottom, and one box to talk in. The box decides by itself
  // whether a message is a question or a change; only a request phrased as a question ("could you cut the intro?")
  // makes it ask once: do it or explain it. The panel around it (AgentPanel) adds its own rows to the log, in time
  // order with the messages, and the tail that always sits at the bottom (questions, the choice being weighed).
  import { tick, untrack, type Snippet } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { appendPair, sayBody } from '../lib/thread';
  import { estimate, answerIntent, merge, nextTurn, plain, type Answering, type DecisionUpdate, type Pending, type Point } from '../lib/conversation';
  import { proposeDirection } from '../lib/direct';
  import { reducedMotion } from '../lib/motion';
  import { cost } from '../lib/remedies';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { ThreadMessage } from '../lib/types';
  import { place, step as wordStep, TITLE_MOST } from '../lib/storyboard';
  import Icon from './Icon.svelte';

  let { take, profile, s, active = false, readOnly = false, onrun, items = [], item, tail, current, filled = false, examples = [], answering = null, question, text = $bindable(''), hasQuestion = $bindable(false), updates = $bindable({}) }: {
    take: string; profile: string; s?: Session; active?: boolean; readOnly?: boolean;
    onrun?: () => void | Promise<void>;
    /** the panel's own rows, placed among the messages by time */
    items?: T[]; item?: Snippet<[T]>;
    /** what always stays at the bottom of the log; `filled` says that it shows something */
    tail?: Snippet; filled?: boolean;
    /** directly above the box: what runs now */
    current?: Snippet;
    /** up to three things to try, shown while nothing has been said yet */
    examples?: string[];
    answering?: Answering | null; question?: Snippet; text?: string; hasQuestion?: boolean;
    updates?: Record<string, DecisionUpdate>;
  } = $props();
  const enabled = $derived(!s || !!app.caps.thread);
  let messages = $state<ThreadMessage[]>([]);
  /** what was said here but lives elsewhere (a change proposed in Review waits for Apply, not in the thread) */
  let local = $state<ThreadMessage[]>([]);
  let phase = $state<'loading' | 'ready' | 'error'>('loading');
  let problem = $state('');
  let dismissed = $state('');
  let queue = $state<Pending[]>([]);
  /** a request phrased as a question, waiting for "do it" or "explain it" */
  let undecided = $state<{ text: string; point: Point | null } | null>(null);
  let sending = $state(false);
  let failed = $state(false);
  let minutes = $state(0);
  let unsure = $state(false);
  let scroll = $state<HTMLElement>();
  let content = $state<HTMLElement>();
  let box = $state<HTMLTextAreaElement>();
  let following = true;
  let fresh = $state(false);
  let noService = $state(false);
  // A decision outcome already shows this exchange in place. Once the run changes the thread owns it again.
  const linked = $derived(new Set(Object.values(updates).flatMap(u => u.pair ?? [])));
  const rows = $derived(merge(items, [...messages.filter(m => !linked.has(m.id)), ...local]));
  const seconds = $derived(s ? estimate(s.run, s.lastSecs) : 0);
  const point = $derived(s?.point);
  const board = $derived(s?.board);
  const pending = $derived(nextTurn(queue, active || !!board?.busy, sending || phase !== 'ready' || failed));
  const said = $derived(messages.length + local.length + queue.length > 0 || !!undecided);
  const confirm = $derived(!!undecided || !!minutes || failed);
  const target = $derived(!confirm && !point && answering?.id !== dismissed ? answering : null);
  $effect(() => { hasQuestion = !!answering || confirm; });
  const questionId = $derived(answering?.id);
  $effect(() => {
    const id = questionId;
    // Never turn an existing draft into an answer when the next question arrives.
    untrack(() => { dismissed = text && id ? id : ''; });
  });
  const tries = $derived(enabled && !readOnly && !text && !point && !answering && !said && phase === 'ready' ? examples.slice(0, 3) : []);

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
  // Newest at the bottom: the log follows what arrives while the reader is at the bottom; scrolled up, it stays where
  // it is and a small "New" button says that something arrived below.
  $effect(() => {
    const view = scroll;
    if (!view || !content || typeof ResizeObserver === 'undefined') return;
    let height = view.scrollHeight;
    let visible = false;
    const observer = new ResizeObserver(() => {
      if (!view.clientHeight) { visible = false; return; }
      if (!visible || following) reveal();
      else if (view.scrollHeight > height + 1) fresh = true;
      visible = true;
      height = view.scrollHeight;
    });
    observer.observe(content);
    observer.observe(view);
    return () => observer.disconnect();
  });
  export function reveal(focus = false) {
    if (!scroll) return;
    fresh = false;
    following = true;
    const prompt = content?.querySelector<HTMLElement>('[data-question]');
    scroll.scrollTop = scroll.scrollHeight;
    if (focus && !prompt) {
      const buttons = content?.querySelectorAll<HTMLButtonElement>('[data-outcome-undo]');
      if (buttons?.length) buttons[buttons.length - 1].focus({ preventScroll: true });
    }
    if (prompt) {
      if (focus) prompt.focus({ preventScroll: true });
      const gap = prompt.getBoundingClientRect().top - scroll.getBoundingClientRect().top;
      if (gap < 0) scroll.scrollTop += gap;
    }
  }
  function onscroll() {
    if (!scroll?.clientHeight) return;
    following = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 32;
    if (following) fresh = false;
  }
  function toEnd() {
    if (!scroll) return;
    following = true;
    fresh = false;
    scroll.scrollTo({ top: scroll.scrollHeight, behavior: reducedMotion() ? 'auto' : 'smooth' });
  }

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

  function reference(mode: 'ask' | 'change', at: Point | null | undefined): Point | null {
    return board && mode === 'ask' ? { at: at?.at ?? 0, id: 'board:' + (at?.part ?? '') } : at ?? null;
  }
  function submit() {
    const clean = text.trim();
    if (!clean || readOnly) return;
    const mode = answerIntent(clean, !!target);
    text = '';
    if (mode === 'answer') {
      target?.send(clean);
      void tick().then(() => reveal());
      return;
    }
    if (mode === 'unsure') undecided = { text: clean, point: point ?? null };
    else queue.push({ text: clean, point: reference(mode, target?.point ?? point), mode });
    if (s) s.point = null;
  }
  function decide(mode: 'ask' | 'change') {
    if (!undecided) return;
    queue.push({ text: undecided.text, point: reference(mode, undecided.point), mode });
    undecided = null;
  }

  $effect(() => {
    const turn = pending;
    if (turn && !minutes) untrack(() => void deliver(turn));
  });

  function echo(you: string, reply: string) {
    const at = new Date().toISOString();
    const n = messages.length + local.length;
    local = [...local, { id: `local-${n}`, from: 'you', text: you, at }, { id: `local-${n + 1}`, from: 'rushes', text: reply, at }];
  }

  async function deliver(turn: Pending, confirmed = false) {
    sending = true;
    const key = turn.decision;
    if (key) updates[key] = { ...updates[key], text: 'Sending the request…', busy: true };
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
        // Review proposes: a change said here waits with the others until Apply makes it so.
        if (s?.review && !key) {
          const reply = await proposeDirection(s, turn.text, turn.point?.at ?? 0, turn.point?.id ?? null, true);
          if (reply === false) throw new Error('not proposed');
          echo(turn.text, reply);
          queue.shift();
          return;
        }
        if (!confirmed && seconds >= 60 && s) {
          // Only count the steps downstream of a known change. Unknown directions
          // use the last whole run as an upper estimate, before any write.
          const parsed = await app.client.parseDirection(take, profile, { text: body.text, at: body.at, id: body.id }).catch(() => null);
          const stages = parsed?.changes.map(c => c.stage) ?? [];
          const duration = stages.length === 1 && stages[0] ? cost(stages[0], s.run, s.lastSecs) ?? seconds : seconds;
          if (duration >= 60) {
            if (key) updates[key] = { text: 'Please confirm the extra time below.' };
            minutes = Math.ceil(duration / 60);
            unsure = parsed?.understood === false; // the server reads it again and may find a change
            return;
          }
        }
      }
      const said = await app.client.say(take, { ...body, mode: turn.mode, undo: turn.undo });
      const changedId = key ? turn.point?.id ?? updates[key]?.id : undefined;
      if (key && key.startsWith((s?.agent.run ?? '') + '/')) {
        if (turn.undo) delete updates[key];
        else if (said.reply.undoable) updates[key] = {
          text: turn.point?.id?.startsWith('removed:') ? 'I put the words back.' : 'I removed it from the edit.',
          id: changedId, undo: said.reply.id, pair: [said.message.id, said.reply.id],
        };
        else delete updates[key]; // a note or unchanged edit has no server undo, so keep the question open
      }
      messages = appendPair(messages, said.message, said.reply);
      if (turn.undo) messages = messages.map(m => m.id === turn.undo ? { ...m, undoable: false } : m);
      queue.shift();
      if (said.run) await onrun?.();
      if (turn.mode !== 'ask') await s?.loadFeedback(changedId);
    } catch {
      if (key) updates[key] = { ...updates[key], busy: false, text: 'I couldn’t send this request.' };
      failed = true;
      app.toast('info', 'Could not send the message. Check the current edit and try again.');
    } finally { sending = false; }
  }
  /** Put the caret in the box (a Change button, the D key in Review). */
  export function focus() { box?.focus(); }
  export function request(key: string, words: string, at: Point) {
    updates[key] = { text: active ? 'I’ll send the removal request when this run ends.' : 'The change is queued.' };
    queue.push({ text: words, point: at, mode: 'change', decision: key });
  }
  function cancel(i: number) {
    const turn = queue[i];
    if (turn.decision) {
      if (turn.undo) updates[turn.decision] = { ...updates[turn.decision], busy: false, text: 'The change is still in place.', undo: turn.undo };
      else delete updates[turn.decision];
    }
    queue.splice(i, 1);
    if (!i) { failed = false; minutes = 0; }
  }
  export function undo(key: string) {
    const i = queue.findIndex(q => q.decision === key);
    if (i >= 0) return cancel(i);
    const undo = updates[key]?.undo;
    if (!undo) return;
    updates[key] = { ...updates[key], text: active ? 'I’ll undo it when this run ends.' : 'Undoing…', busy: true };
    queue.push({ mode: 'undo', undo, text: 'Undo', point: null, decision: key });
  }
</script>

<div class="scroll-wrap">
  <div class="scroll" bind:this={scroll} {onscroll}>
    <div class="log" aria-label="Conversation with the agent" role="log" aria-live="polite" bind:this={content}>
      {#if enabled && phase === 'loading'}
        <p class="quiet">Loading messages…</p>
      {:else if phase === 'error'}
        <div class="msg" role="alert"><p>Could not load messages.</p><details><summary>Details <Icon name="chevron-down" size={12} /></summary>{problem}</details><button class="btn sm" onclick={load}>Try again</button></div>
      {:else if !rows.length && !filled && !queue.length}
        <p class="quiet">Say what to change, or ask about the edit.</p>
      {/if}
      {#each rows as row (row.key)}
        {#if row.item}
          {@render item?.(row.item)}
        {:else if row.message}
          {@const m = row.message}
          <div class="msg enter" class:you={m.from === 'you'} data-testid="thread-message">
            <p>{m.from === 'you' ? m.text : m.status === 'noted' ? 'Noted for review. Nothing changed.' : plain(m.text)}</p>
            {#if m.status === 'noted'}<small>Not applied · kept as a note</small>{/if}
            {#if m.status === 'unchanged'}<small>Already so</small>{/if}
            {#if (m.undoable && !readOnly) || m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
              <div class="acts">
                {#if m.undoable && !readOnly}
                  <button class="btn sm" disabled={queue.some(q => q.undo === m.id)} onclick={() => queue.push({ mode: 'undo', undo: m.id, text: 'Undo', point: null })}><Icon name="undo" size={14} />Undo</button>
                {/if}
                {#if m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
                  <details class="more"><summary>Details <Icon name="chevron-down" size={12} /></summary><p>{m.text} {m.decisions?.join(', ')}</p>
                    {#if m.status === 'applied'}<small>Applied{m.rerun_from ? ' · re-runs from ' + m.rerun_from : ''}</small>{/if}
                  </details>
                {/if}
              </div>
            {/if}
          </div>
        {/if}
      {/each}
      {@render tail?.()}
      {#each queue as q, i}
        {#if !q.decision}<div class="msg you">{q.text}<small>{!i && sending ? 'Reading…' : active || board?.busy ? 'Queued · I’ll read this when the run ends.' : 'Queued'}</small></div>{/if}
      {/each}
      {#if !confirm}{@render question?.()}{/if}
      {#if undecided}
        <div class="msg you">{undecided.text}</div>
        <div class="msg enter" tabindex="-1" data-question data-testid="agent-question">
          <p>Do it or explain it?</p>
          <div class="acts"><button class="btn sm" onclick={() => decide('change')}>Do it</button><button class="btn sm" onclick={() => decide('ask')}>Explain it</button><button class="btn sm ghost" onclick={() => { text = undecided?.text ?? ''; undecided = null; }}>Neither</button></div>
        </div>
      {/if}
      {#if !undecided && (failed || minutes)}
        <div class="msg enter" tabindex="-1" data-question data-testid="agent-question">
          <p>{failed ? 'Could not send. Try again when the project is free.' : unsure ? `If this changes the edit, updating the video could take about ${minutes} min. Go ahead?` : `Updating the video could take about ${minutes} min. Make this change?`}</p>
          <div class="acts">
            <button class="btn sm" onclick={() => { if (failed) failed = false; else if (pending) { minutes = 0; void deliver(pending, true); } }}>{failed ? 'Try again' : unsure ? 'Go ahead' : 'Make change'}</button>
            <button class="btn sm ghost" onclick={() => cancel(0)}>Cancel</button>
          </div>
        </div>
      {/if}
    </div>
  </div>
  {#if fresh}<button class="btn sm new enter" onclick={toEnd}><Icon name="down" size={14} />New</button>{/if}
</div>
{#if tries.length}
  <div class="tries" aria-label="Things to try">
    {#each tries as t (t)}<button class="btn sm" onclick={() => { text = t; void tick().then(() => box?.focus()); }}>{t}</button>{/each}
  </div>
{/if}
{@render current?.()}
{#if enabled}
  <form onsubmit={e => { e.preventDefault(); submit(); }}>
    {#if readOnly}<small>Choose an installed profile to send messages.</small>{/if}
    {#if noService && !target}<small>Choose a service in Settings for questions.</small>{/if}
    {#if active && !target && text}<small>I’ll read it when this run ends.</small>{/if}
    <textarea bind:this={box} bind:value={text} rows="2" maxlength="2000" data-agent-box aria-label="Message to Rushes"
      placeholder={target ? 'Type your answer' : 'Ask about the edit or request a change.'} onkeydown={e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
    }}></textarea>
    <div class="send">
      {#if target}<button class="chip" type="button" aria-label="Stop answering: {target.label}" onclick={() => { dismissed = target!.id; box?.focus(); }}><span>Answering: {target.label}</span><Icon name="x" size={12} /></button>
      {:else if point}<button class="chip" type="button" aria-label="Remove reference to {point.label ?? fmtTime(point.at)}" onclick={() => { if (s) s.point = null; }}><span>About {point.label ?? fmtTime(point.at)}</span><Icon name="x" size={12} /></button>{/if}
      <button class="btn go" disabled={!text.trim() || readOnly}>{target && answerIntent(text, true) === 'answer' ? 'Answer' : 'Send'}</button>
    </div>
  </form>
{/if}

<style>
  .scroll-wrap { position: relative; flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .scroll { flex: 1; min-height: 0; overflow: auto; overscroll-behavior: contain; }
  .log { min-height: 100%; display: flex; flex-direction: column; gap: var(--s-6); padding: var(--s-6) var(--s-5) var(--s-5); overflow-wrap: anywhere; }
  .log > :global(:first-child) { margin-top: auto; }
  .quiet { color: var(--c-muted); }
  /* one voice: the agent's words sit on the pane, the person's in a soft bubble on the right */
  .log :global(.msg) { display: flex; flex-direction: column; gap: var(--s-3); max-width: 100%; }
  .log :global(.msg > p) { text-wrap: pretty; }
  .log :global(.msg.you) { align-self: flex-end; max-width: 86%; padding: var(--s-3) var(--s-5); border-radius: var(--r-lg) var(--r-lg) var(--r-xs) var(--r-lg); background: var(--c-raised); white-space: pre-wrap; }
  .log :global(.acts) { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3); }
  /* a ghost button under a message is read as its words: no side padding, so it lines up with the text above, also
     after a wrap. The hover bar of a sure choice floats over the message and keeps its padding. */
  .log :global(.acts:not(.hover) > .btn.ghost) { padding-inline: 0; }
  .log :global(.acts:not(.hover) > .btn.ghost:hover), .log :global(.acts:not(.hover) > .btn.ghost[aria-expanded='true']) { background: transparent; text-decoration: underline; text-underline-offset: 3px; }
  .log :global(small) { display: block; color: var(--c-muted); font-size: var(--fs-sm); }
  .log :global(details.more) { color: var(--c-muted); font-size: var(--fs-sm); }
  .log :global(details.more > summary) { display: inline-flex; gap: var(--s-1); align-items: center; min-height: var(--h-xs); padding: 0 var(--s-3); border-radius: var(--r-xs); cursor: pointer; list-style: none; }
  .log :global(details.more > summary::-webkit-details-marker) { display: none; }
  .log :global(details.more > summary:hover) { background: var(--c-hover); color: var(--c-text); }
  .log :global(details.more[open]) { flex-basis: 100%; }
  .log :global(details.more > :not(summary)) { margin-top: var(--s-2); padding-left: var(--s-3); }
  .new { position: absolute; bottom: var(--s-4); left: 50%; transform: translateX(-50%); box-shadow: var(--e-pop); }
  .new:active { transform: translateX(-50%) scale(0.98); }
  .tries { display: flex; flex-wrap: wrap; gap: var(--s-3); padding: var(--s-3) var(--s-5) 0; }
  .tries .btn { background: transparent; border: 1px solid var(--c-line); color: var(--c-muted); }
  .tries .btn:hover { color: var(--c-text); background: var(--c-hover); }
  form { flex: none; margin: var(--s-4) var(--s-5) var(--s-5); padding: var(--s-4) var(--s-4) var(--s-3); border: 1px solid var(--c-line-strong); border-radius: var(--r-lg); background: var(--c-raised); transition: border-color var(--m-fast) var(--ease); }
  form:focus-within { border-color: var(--c-muted); }
  form > small { display: block; margin-bottom: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  textarea { display: block; width: 100%; min-height: 48px; max-height: 30dvh; padding: 0; resize: none; field-sizing: content; color: inherit; background: transparent; border: 0; font: inherit; outline: none; }
  textarea::placeholder { color: var(--c-faint); }
  .send { display: flex; align-items: center; gap: var(--s-3); margin-top: var(--s-3); }
  .chip { min-width: 0; max-width: 100%; border: 0; background: var(--c-hover); cursor: pointer; }
  .chip span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .chip:hover { color: var(--c-text); }
  /* Send stands out only once there is something to send; the screen's one primary button stays the view's own */
  .go { margin-left: auto; font-weight: 600; }
  .go:not(:disabled) { background: var(--c-text); color: var(--c-bg); }
  .go:not(:disabled):hover { background: color-mix(in oklch, var(--c-text) 88%, var(--c-bg)); }
  @media (pointer: coarse) { .log :global(details.more > summary), .log :global(.btn), .tries .btn, .chip, .go, .new { min-height: var(--h-touch); } }
</style>
