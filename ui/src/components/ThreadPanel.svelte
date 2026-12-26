<script lang="ts" generics="T extends { key: string; time: number }">
  // The conversation with the agent: one log, newest at the bottom, and one box to talk in. The box decides by itself
  // whether a message is a question or a change; only a request phrased as a question ("could you cut the intro?")
  // makes it ask once: do it or explain it. The panel around it (AgentPanel) adds its own rows to the log, in time
  // order with the messages, and the tail that always sits at the bottom (questions, the choice being weighed).
  import { whenBack } from '../lib/whenBack.svelte';
  import { tick, untrack, type Snippet } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { ApiError } from '../lib/api';
  import { appendPair, sayBody } from '../lib/thread';
  import { estimate, intent, option, merge, nextTurn, plain, arrived, type Answering, type Pending, type Point, understoodLine } from '../lib/conversation';
  import { reducedMotion } from '../lib/motion';
  import { cost } from '../lib/remedies';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { ThreadMessage } from '../lib/types';
  import { place, step as wordStep, TITLE_MOST } from '../lib/storyboard';
  import { stepInSentence } from '../lib/stepNames';
  import { keepTyped, readTyped, typedKey } from '../lib/typed';
  import { taken, WaitingLine, type Turn } from '../lib/waitingLine';
  import { whileVisible } from '../lib/whileVisible';
  import Icon from './Icon.svelte';

  let { take, profile, s, active = false, readOnly = false, onrun, items = [], join, item, tail, filled = false, examples = [], answering = null, question, text = $bindable(''), blocking = $bindable(false), waiting = $bindable([]), matchTake, timed, onsent }: {
    take: string; profile: string; s?: Session; active?: boolean; readOnly?: boolean;
    onrun?: () => void | Promise<void>;
    /** the panel's own rows, placed among the messages by time */
    items?: T[]; item?: Snippet<[T]>;
    /** one row for two of them that follow each other, or null */
    join?: (last: T, row: T) => T | null;
    /** what always stays at the bottom of the log; `filled` says that it shows something */
    tail?: Snippet; filled?: boolean;
    examples?: string[];
    answering?: Answering | null; question?: Snippet; text?: string; blocking?: boolean;
    /** the questions whose answers wait in line; `onsent` says that one was delivered */
    waiting?: string[]; onsent?: (about: string) => void;
    timed?: Snippet<[string]>;
    matchTake?: (text: string) => boolean;
  } = $props();
  const client = $derived(s?.client ?? app.client);
  const enabled = $derived(!s || !!app.caps.thread);
  let messages = $state<ThreadMessage[]>([]);
  let phase = $state<'loading' | 'ready' | 'error'>('loading');
  let problem = $state('');
  let replyId = $state('');
  // The messages that wait, the same in every tab of this project.
  const line = untrack(() => new WaitingLine(s?.project ?? take, profile));
  const kept = line.read();
  let queue = $state<Turn[]>(kept);
  /** a request phrased as a question, waiting for "do it" or "explain it" */
  const undecidedKey = untrack(() => typedKey(s?.project ?? take, profile, 'undecided'));
  let undecided = $state<{ text: string; point: Point | null } | null>(readTyped(undecidedKey));
  let sending = $state<Turn | null>(null);
  let failed = $state<Turn | null>(null);
  const interrupted = $derived(!!failed && !failed.lost);
  let minutes = $state(0);
  let unsure = $state(false);
  let understood = $state(''); // one line: what was read in the request, where, and what it does to the length
  let scroll = $state<HTMLElement>();
  let content = $state<HTMLElement>();
  let box = $state<HTMLTextAreaElement>();
  let following = true;
  let fresh = $state(false);
  let noService = $state(false);
  const rows = $derived(merge(items, messages, join));
  const seconds = $derived(s ? estimate(s.run, s.lastSecs) : 0);
  const point = $derived(s?.point);
  const board = $derived(s?.board);
  // After a reload, a change waits until the page knows whether a run is going (and a storyboard change, for its board).
  const unknown = $derived(!!kept.length && !!s && (!s.runKnown || (!!queue[0]?.point?.part && !board?.now)));
  const during = $derived(!!app.caps.live_edit && !!s);
  /** another tab is sending one: the next waits for its turn */
  const elsewhere = $derived(queue.some(q => q !== sending && !!q.by));
  const pending = $derived(nextTurn(queue, active || unknown || !!board?.busy, !!sending || elsewhere || !!app.lost || (!!s && !s.canSend) || phase !== 'ready' || !!failed, during && !unknown && !board?.busy));
  /** said in another browser while the run works: the server holds them, so they are here too */
  const held = $derived((s?.live.waiting ?? []).filter(w => w.kind === 'chat' && w.state === 'waiting' && !queue.some(q => q.held === w.id || (q === sending && (q.words ?? q.text) === w.say))));
  const said = $derived(messages.length + queue.length + held.length > 0 || !!undecided);
  const confirm = $derived(!!undecided || !!minutes || !!failed);
  const target = $derived(!confirm && !point && answering?.id === replyId ? answering : null);
  const choice = $derived(!point && !confirm && answering ? option(text, answering.options) : undefined);
  const willAsk = $derived(!target && !choice && intent(text) === 'ask');
  $effect(() => { blocking = confirm; });
  $effect(() => { waiting = queue.flatMap(q => q.about ?? []); });
  $effect(() => line.write($state.snapshot(queue) as Turn[]));
  $effect(() => keepTyped(undecidedKey, undecided));
  $effect(() => line.follow(sync));
  /** What the other tabs did with the line. */
  function sync() {
    line.write($state.snapshot(queue) as Turn[]);
    const { turns, gone } = line.merge(queue);
    for (const turn of gone) { const i = queue.findIndex(q => q.key === turn.key); if (!i) minutes = 0; queue.splice(i, 1); if (turn.about) onsent?.(turn.about); }
    for (const turn of turns) {
      const have = queue.find(q => q.key === turn.key);
      if (!have) queue.push(turn);
      else if (have !== sending) { have.sent = turn.sent; have.held = turn.held; have.why = turn.why; have.lost = turn.lost; have.again = turn.again; have.by = turn.by; have.at = turn.at; }
    }
    if (queue[0]?.by) minutes = 0; // answered in another tab
    queue.sort((a, b) => (a.key < b.key ? -1 : 1));
    if (failed && (failed.by || !queue.includes(failed))) failed = null;
    if (gone.length && !sending) void load();
    else stuck();
  }
  /** One that went out and never arrived: the person says what to do. A tab that is still sending it is left alone. */
  function stuck() {
    if (sending || failed || phase !== 'ready') return;
    for (const turn of queue) if (turn.by && !taken(turn)) turn.by = undefined;
    failed = queue.find(q => ((q.sent !== undefined && !q.again) || q.lost) && !q.held && !q.by) ?? null;
  }
  $effect(() => {
    if (!elsewhere) return;
    const look = setInterval(() => { if (queue.some(q => q.by && !taken(q))) void load(); }, 5000);
    return () => clearInterval(look);
  });
  $effect(() => { if (point || answering?.id !== replyId) replyId = ''; });
  const tries = $derived(enabled && !readOnly && !text && !point && !answering && !said && phase === 'ready' ? examples.slice(0, 2) : []);
  export function writeAnswer(id: string) {
    if (s) s.point = null;
    replyId = id;
    void tick().then(() => box?.focus());
  }

  async function load() {
    if (!enabled) return;
    phase = 'loading';
    try {
      messages = (await client.thread(take)).messages;
      if (!sending && !failed) {
        for (const turn of queue.filter(q => !q.held && !taken(q) && arrived(q, messages))) done(turn);
      }
      phase = 'ready';
      stuck();
    } catch (e) {
      problem = e instanceof Error ? e.message : String(e);
      phase = 'error';
    }
  }
  $effect(() => { void take; void enabled; untrack(() => void load()); });
  whenBack(() => { if (phase === 'error') void load(); });
  $effect(() => {
    if (s && enabled && app.caps.ai_services) void app.client.aiServices(profile).then(data => {
      noService = data.none.in_use || (data.provider === 'auto' && !data.local.in_use && !data.routing?.available.length);
    }).catch(() => {});
  });
  // A change said while a run works: when the run has picked it up, the message and its answer are in the conversation.
  // A server that started again knows nothing of it: it is sent once more.
  $effect(() => {
    if (!during || !s?.live.known) return;
    const now = s.live.waiting;
    untrack(() => {
      let took = false;
      for (const turn of queue.filter(q => q.held)) {
        const w = now.find(x => x.id === turn.held);
        if (w?.state === 'waiting') continue;
        turn.held = undefined;
        if (!w) turn.sent = undefined;
        else if (w.state === 'refused' && !w.result) { turn.why = w.why ?? 'It could not be applied.'; turn.sent = undefined; }
        else { done(turn); took = true; }
      }
      if (took) void load();
    });
  });
  // The run is asked about them, wherever the person is.
  $effect(() => {
    if (!during || !queue.some(q => q.held)) return;
    return whileVisible(() => void s!.live.refresh(), 1500);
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
    if (focus && !prompt) box?.focus({ preventScroll: true });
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
    const offered = choice;
    const reply = target ?? (offered ? answering : null);
    const mode = intent(clean);
    text = '';
    if (reply) {
      replyId = '';
      reply.send(offered ?? clean, clean);
      void tick().then(() => reveal());
      return;
    }
    if (!point && !confirm && matchTake?.(clean)) return;
    if (mode === 'unsure') undecided = { text: clean, point: point ?? null };
    else add({ text: clean, point: reference(mode, point), mode });
    if (s && !(s.review && point?.id)) s.point = null;
  }
  function decide(mode: 'ask' | 'change') {
    if (!undecided) return;
    add({ text: undecided.text, point: reference(mode, undecided.point), mode });
    undecided = null;
  }

  $effect(() => {
    const turn = pending;
    if (turn && !minutes) untrack(() => void deliver(turn));
  });

  export function request(text: string, words: string, point: Point | null, about: string, cancel: () => void) {
    add({ text, words, point, mode: 'change', about, cancel });
    void tick().then(() => reveal());
  }

  const add = (turn: Pending) => { queue.push({ ...turn, key: line.key() }); };
  function done(turn: Turn) {
    line.drop(turn.key); // said at once: the panel may be closed by now
    const i = queue.indexOf(turn);
    if (i >= 0) queue.splice(i, 1);
    if (turn.about) onsent?.(turn.about);
  }
  /** Whether a message whose answer was lost is in the conversation: then it is not sent again. */
  async function here(turn: Turn): Promise<boolean> {
    const now = await client.thread(take).then(r => r.messages, () => null);
    if (!now || !arrived(turn, now)) return false;
    messages = now;
    done(turn);
    return true;
  }
  async function deliver(turn: Turn, confirmed = false) {
    if (s && !s.canSend) return;
    sending = turn;
    let claimed = false;
    const claim = async () => (claimed ||= await line.claim($state.snapshot(turn) as Turn));
    const run = s && turn.mode !== 'ask' ? s.runRequest() : runRequestFor(profile, autonomy.level, app.caps.signoff);
    if (!run) {
      sending = null;
      failed = turn;
      return;
    }
    const body = sayBody(turn.text, turn.point?.at ?? null, turn.point?.id ?? null, run);
    try {
      if (turn.mode === 'change') {
        if (turn.point?.part || board) { if (!(await claim()) || (s && !s.canSend)) return; }
        if (changeBoard(turn.text, turn)) return done(turn);
        if (turn.point?.part) {
          app.toast('info', 'Select a part and try “move this earlier”, “remove this” or “restore this”.');
          done(turn);
          if (!text) text = turn.text;
          return;
        }
        if (!confirmed && seconds >= 60 && s && !active) {
          // Only count the steps downstream of a known change. Unknown directions
          // use the last whole run as an upper estimate, before any write.
          const parsed = await client.parseDirection(take, profile, { text: body.text, at: body.at, id: body.id }).catch(() => null);
          const stages = parsed?.changes.map(c => c.stage) ?? [];
          const duration = parsed?.refused ? 0 : stages.length === 1 && stages[0] ? cost(stages[0], s.run, s.lastSecs) ?? seconds : seconds;
          if (duration >= 60) {
            const pack = parsed?.understood ? await app.client.reviewPack(take, profile).catch(() => null) : null;
            understood = understoodLine(parsed, pack);
            minutes = Math.ceil(duration / 60);
            unsure = parsed?.understood === false; // the server reads it again and may find a change
            return;
          }
        }
      }
      if (!(await claim()) || (s && !s.canSend)) return;
      turn.sent ??= messages.length;
      turn.lost = undefined;
      line.write($state.snapshot(queue) as Turn[]); // before it goes out: the page may close at any moment
      const said = await client.say(take, { ...body, mode: turn.mode, undo: turn.undo, words: turn.words, ...(during && active && turn.mode !== 'ask' ? { during } : {}) }, turn.key);
      if (said.waiting) {
        turn.held = said.waiting.id;
        void s?.live.refresh();
        return;
      }
      messages = appendPair(messages, said.message, said.reply);
      if (turn.undo) messages = messages.map(m => m.id === turn.undo ? { ...m, undoable: false } : m);
      done(turn);
      if (said.run) await onrun?.();
      if (turn.mode !== 'ask') await s?.loadFeedback(turn.point?.id);
    } catch (e) {
      // it came in before, and its answer is being written: it is waited for, not sent again
      const waited = e instanceof ApiError && e.saidAlready ? 60 : 1;
      // the answer was lost, or the message: the conversation knows
      let there = false;
      for (let n = 0; n < waited && !there && turn.sent !== undefined && queue.includes(turn); n++) {
        if (n) await new Promise((ok) => setTimeout(ok, 2000));
        there = await here(turn);
      }
      if (there) {
        if (turn.mode !== 'ask') { await onrun?.(); await s?.loadFeedback(turn.point?.id); }
        return;
      }
      if (!queue.includes(turn)) {
        app.toast('info', 'Message delivered. Reload to see the latest edit.');
        return;
      }
      turn.lost = true;
      turn.again = undefined;
      failed = turn;
      app.toast('info', 'Could not send the message. Check the current edit and try again.');
    } finally {
      sending = null;
      if (claimed) { line.write($state.snapshot(queue) as Turn[]); line.release(turn); }
      sync();
    }
  }
  async function retry(turn: Turn) {
    failed = null;
    sending = turn;
    // `sent` stays: it says where in the conversation to look for it
    if (!(turn.sent !== undefined && (await here(turn)))) { turn.lost = undefined; turn.again = true; line.write($state.snapshot(queue) as Turn[]); }
    sending = null;
  }
  /** Put the caret in the box (a Change button, the D key in Review). */
  export function focus() { box?.focus(); }
  function cancel(i: number) {
    queue[i].cancel?.();
    queue.splice(i, 1);
    if (failed && !queue.includes(failed)) failed = null;
    if (!i) minutes = 0;
  }
</script>

<div class="scroll-wrap">
  <div class="scroll" bind:this={scroll} {onscroll}>
    <div class="log" aria-label="Conversation with the agent" role="log" aria-live="polite" bind:this={content}>
      {#if enabled && phase === 'loading'}
        <p class="quiet">Loading messages…</p>
      {:else if phase === 'error'}
        <div class="msg" role="alert"><p>Could not load messages.</p><details class="more"><summary>Details <Icon name="chevron-down" size={12} /></summary>{problem}</details><button class="btn sm" onclick={load}>Try again</button></div>
      {:else if !rows.length && !filled && !queue.length && !held.length}
        <p class="quiet">Say what to change, or ask about the edit.</p>
      {/if}
      {#each rows as row (row.key)}
        {#if row.item}
          {@render item?.(row.item)}
        {:else if row.message}
          {@const m = row.message}
          <div class="msg enter" class:you={m.from === 'you'} data-testid="thread-message">
            <p>{#if m.from === 'you'}{m.text}{:else if timed}{@render timed(plain(m.text))}{:else}{plain(m.text)}{/if}</p>
            {#if m.status === 'noted'}<small>Not applied · kept as a note</small>{/if}
            {#if (m.undoable && !readOnly) || m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
              <div class="acts">
                {#if m.undoable && !readOnly}
                  <button class="btn sm" disabled={queue.some(q => q.undo === m.id)} onclick={() => add({ mode: 'undo', undo: m.id, text: 'Undo', point: null })}><Icon name="undo" size={14} />Undo</button>
                {/if}
                {#if m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
                  <details class="more"><summary>Details <Icon name="chevron-down" size={12} /></summary><p>{m.text} {m.decisions?.join(', ')}</p>
                    {#if m.status === 'applied'}<small>Applied{m.rerun_from ? ' · re-runs from ' + stepInSentence(m.rerun_from) : ''}</small>{/if}
                  </details>
                {/if}
              </div>
            {/if}
          </div>
        {/if}
      {/each}
      {@render tail?.()}
      {#each held as w (w.id)}<div class="msg you">{w.say}<small>The run picks this up</small></div>{/each}
      {#each queue as q, i}
        <div class="msg you">{q.words ?? q.text}
          {#if q === sending || q.by}<small>Reading…</small>
          {:else if q.held}<small>The run picks this up</small>
          {:else if q.why}<small>Not applied: {q.why}</small><button class="btn sm ghost" onclick={() => cancel(i)}>Dismiss</button>
          {:else if q !== failed && (i || !minutes)}
            <small>Queued</small><button class="btn sm ghost" onclick={() => cancel(i)}>Cancel</button>
          {/if}
        </div>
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
          {#if !failed && (understood || unsure)}<p data-testid="understood">{understood || 'I could not tell yet what to change. I will read it again when you go ahead.'}</p>{/if}
          <p>{failed ? interrupted ? 'The page closed while this message was being sent. Send it again?' : 'Could not send. Try again when the project is free.' : unsure ? `If this changes the edit, updating the video could take about ${minutes} min. Go ahead?` : `Updating the video could take about ${minutes} min. Make this change?`}</p>
          <div class="acts">
            <button class="btn sm" onclick={() => { if (failed) void retry(failed); else if (pending) { minutes = 0; void deliver(pending, true); } }}>{failed ? interrupted ? 'Send again' : 'Try again' : unsure ? 'Go ahead' : 'Make change'}</button>
            <button class="btn sm ghost" onclick={() => cancel(failed ? queue.indexOf(failed) : 0)}>Cancel</button>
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
{#if enabled || target}
  <form onsubmit={e => { e.preventDefault(); submit(); }}>
    {#if readOnly}<small>Choose an installed profile to send messages.</small>{/if}
    {#if noService && !target}<small>Choose a service in Settings for questions.</small>{/if}
    {#if enabled && active && !during}<small>Changes wait until this run ends</small>{/if}
    {#if point}
      {@const label = point.label && point.id && !point.part ? point.label + ', ' + fmtTime(point.at) : point.label ?? fmtTime(point.at)}
      <button class="chip" type="button" aria-label="Remove reference to {label}" onclick={() => { if (s) s.point = null; box?.focus(); }}><span>About {label}</span><Icon name="x" size={12} /></button>
    {:else if target}
      <button class="chip" type="button" aria-label="Cancel reply" onclick={() => { replyId = ''; box?.focus(); }}><span>Answering: {target.label}</span><Icon name="x" size={12} /></button>
    {/if}
    <textarea bind:this={box} bind:value={text} rows="2" maxlength="2000" data-agent-box aria-label="Message to Rushes"
      placeholder="Ask or request a change" onkeydown={e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
    }}></textarea>
    <div class="send">
      <button class="btn go" disabled={!text.trim() || readOnly}>{!enabled ? 'Save note' : active && !willAsk && !during ? 'Queue' : 'Send'}</button>
    </div>
  </form>
{/if}

<style>
  .scroll-wrap { position: relative; flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .scroll { flex: 1; min-height: 0; overflow: auto; overscroll-behavior: contain; }
  .log { display: flex; flex-direction: column; gap: var(--s-6); padding: var(--s-5); overflow-wrap: anywhere; }
  .quiet { color: var(--c-muted); }
  /* one voice: the agent's words sit on the pane, the person's in a soft bubble on the right */
  .log :global(.msg) { display: flex; flex-direction: column; gap: var(--s-3); max-width: 100%; }
  .log :global(.msg > p) { text-wrap: pretty; }
  .log :global(.msg.you) { align-self: flex-end; max-width: 86%; padding: var(--s-3) var(--s-5); border-radius: var(--r-lg) var(--r-lg) var(--r-xs) var(--r-lg); background: var(--c-raised); white-space: pre-wrap; }
  .log :global(.acts) { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3); }
  .log :global(.acts > .btn.ghost) { padding-inline: 0; }
  .log :global(.acts > .btn.ghost:hover), .log :global(.acts > .btn.ghost[aria-expanded='true']) { background: transparent; text-decoration: underline; text-underline-offset: 3px; }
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
  form:focus-within { border-color: var(--c-accent); }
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
