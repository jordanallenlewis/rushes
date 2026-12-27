<script lang="ts" generics="T extends { key: string; time: number }">
  // The conversation with the agent: one log, newest at the bottom, and one box to talk in. The box decides by itself
  // whether a message is a question or a change; only a request phrased as a question ("could you cut the intro?")
  // makes it ask once: do it or explain it. The panel around it (AgentPanel) adds its own rows to the log, in time
  // order with the messages, and the tail that always sits at the bottom (questions, the choice being weighed).
  import { tick, untrack, type Snippet } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { appendPair, sayBody } from '../lib/thread';
  import { estimate, intent, option, merge, nextTurn, plain, arrived, keepWaiting, readWaiting, type Answering, type Pending, type Point, understoodLine } from '../lib/conversation';
  import { reducedMotion } from '../lib/motion';
  import { openRequest } from '../lib/openRequest.svelte';
  import { addNote } from '../lib/reviewModel';
  import { cost } from '../lib/remedies';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { ThreadMessage } from '../lib/types';
  import { upTo } from '../lib/storyboard';
  import { removedSentences, saidOf, withCut } from '../lib/words';
  import { boardDirection, type BoardReply } from '../lib/boardDirections';
  import { stepInSentence } from '../lib/stepNames';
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
  const enabled = $derived(!s || !!app.caps.thread);
  let messages = $state<ThreadMessage[]>([]);
  let phase = $state<'loading' | 'ready' | 'error'>('loading');
  let problem = $state('');
  let replyId = $state('');
  const kept = untrack(() => readWaiting(take, profile));
  let queue = $state<Pending[]>(kept.queue);
  /** a request phrased as a question, waiting for "do it" or "explain it" */
  let undecided = $state<{ text: string; point: Point | null } | null>(kept.undecided);
  let sending = $state<Pending | null>(null);
  let asking = $state<Pending | null>(null);
  let offered = $state<{ text: string; point: Point | null; result: BoardReply } | null>(null);
  let failed = $state<Pending | null>(null);
  let interrupted = $state(false);
  let minutes = $state(0);
  let unsure = $state(false);
  let understood = $state(''); // one line: what was read in the request, where, and what it does to the length
  let scroll = $state<HTMLElement>();
  let content = $state<HTMLElement>();
  let box = $state<HTMLTextAreaElement>();
  let following = true;
  let fresh = $state(false);
  let noService = $state(true);
  const rows = $derived(merge(items, messages, join));
  const seconds = $derived(s ? estimate(s.run, s.lastSecs) : 0);
  const point = $derived(s?.point);
  const board = $derived(s?.board);
  // After a reload, a change waits until the page knows whether a run is going (and a storyboard change, for its board).
  const unknown = $derived(!!kept.queue.length && !!s && (!s.runKnown || (!!queue[0]?.point?.id?.startsWith('board:') && !board?.now)));
  const during = $derived(!!app.caps.live_edit && !!s);
  const questionTurn = $derived(!asking && phase === 'ready' && queue.find(q => q.mode === 'ask' && q !== failed && !q.why));
  const pending = $derived(nextTurn(queue.filter(q => q.mode !== 'ask'), active || unknown || !!board?.busy, !!sending || phase !== 'ready' || !!failed, during && !unknown && !board?.busy));
  const said = $derived(messages.length + queue.length > 0 || !!undecided);
  const confirm = $derived(!!undecided || !!minutes || !!failed);
  const target = $derived(!confirm && !point && answering?.id === replyId ? answering : null);
  const choice = $derived(!point && !confirm && answering ? option(text, answering.options) : undefined);
  const willAsk = $derived(!target && !choice && intent(text) === 'ask');
  $effect(() => { blocking = confirm; });
  $effect(() => { waiting = queue.flatMap(q => q.about ?? []); });
  const requestId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
  $effect(() => {
    for (const turn of queue) turn.request_id ??= requestId();
    keepWaiting(take, profile, { queue, undecided });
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
      const thread = await app.client.thread(take, profile);
      messages = thread.messages;
      // A different tab may already have handed this message to the running edit.
      for (const w of thread.waiting ?? []) {
        if (w.state !== 'waiting' || !w.say || queue.some(q => q.held === w.id)) continue;
        queue.push({ text: w.say, held: w.id, point: null, mode: 'change' });
      }
      if (!sending && !asking && !failed) {
        for (const turn of queue.filter(q => !q.held && arrived(q, messages))) done(turn);
        failed = queue.find(q => q.sent !== undefined && !q.held) ?? null;
        interrupted = !!failed;
      }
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
  // A change said while a run works: when the run has picked it up, the message and its answer are in the conversation.
  // After a restart, check the saved pair before offering to retry.
  $effect(() => {
    if (!during || !s?.live.known) return;
    const now = s.live.waiting;
    untrack(() => {
      let took = false;
      for (const turn of queue.filter(q => q.held)) {
        const w = now.find(x => x.id === turn.held);
        if (w?.state === 'waiting') continue;
        turn.held = undefined;
        if (!w) { took = true; continue; }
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
  function changeBoard(clean: string, point: Point | null, choice?: NonNullable<BoardReply['options']>[number]) {
    if (!board?.now || !board.answer || readOnly || board.busy) {
      app.toast('info', 'Open the storyboard to change its parts.');
      return;
    }
    const result = boardDirection(clean, point?.part, board.now, board.beats, board.answer.words, board.entries, board.strategy);
    const edit = choice ? result.options?.find(o => o.say === choice.say && o.focus === choice.focus && JSON.stringify(o.set) === JSON.stringify(choice.set)) : result.edit;
    if (!edit) {
      offered = { text: clean, point, result };
      return;
    }
    offered = null;
    if (Object.keys(edit.set).length) board.edit(upTo(clean, 96) + '\n' + upTo(edit.say, 103), edit.set);
    if (edit.focus) board.select?.(edit.focus);
  }

  function reference(at: Point | null | undefined): Point | null {
    if (!board) return at ?? null;
    const part = at?.part ?? board.now?.parts.find(p => p.keep)?.id;
    return { ...at, part, at: at?.at ?? 0, id: 'board:' + (part ?? '') };
  }

  async function removeSentence(pick: NonNullable<ThreadMessage['picks']>[number]) {
    if (!s) return;
    const rows = s.review?.list ?? (await app.client.reviewPack(take, profile).catch(() => null))?.cuts;
    const previous = s.changes.find(c => c.id === pick.id);
    if (!rows?.some(d => d.id === pick.id && d.rev === pick.rev && !d.stale) || (previous && previous.rev !== pick.rev)) {
      app.toast('info', 'That sentence changed, so choose it again in Edit.');
      return;
    }
    if (previous?.action === 'reject' || s.fb.votes[pick.id]?.action === 'reject') {
      app.toast('info', 'This whole piece is already marked for removal.');
      return;
    }
    const sids = removedSentences(previous?.fb);
    if (sids.includes(pick.sid)) return;
    const fields = { ...previous?.fb, sid: sids.length ? undefined : pick.sid, sids: sids.length ? [...sids, pick.sid] : undefined };
    const said = saidOf(previous);
    said.sentences = [said.sentences, 'Remove “' + pick.text + '”'].filter(Boolean).join('; ');
    if (s.review) s.review.pick(pick.id);
    else { openRequest.decision = pick.id; app.go({ view: 'review' }); }
    s.edit((fb, changes) => ({ fb, changes: withCut(changes, pick, fields, said, previous?.t) }), pick.id);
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
    if (mode === 'unsure') undecided = { text: clean, point: reference(point) };
    else queue.push({ text: clean, point: reference(point), mode });
    if (s && !board && !(s.review && point?.id)) s.point = null;
  }
  function decide(mode: 'ask' | 'change') {
    if (!undecided) return;
    queue.push({ text: undecided.text, point: undecided.point, mode });
    undecided = null;
  }

  $effect(() => {
    const ask = questionTurn;
    if (ask) untrack(() => void deliver(ask));
  });
  $effect(() => {
    const turn = pending;
    if (turn && !minutes) untrack(() => void deliver(turn));
  });

  export function request(text: string, words: string, point: Point | null, about: string, cancel: () => void) {
    queue.push({ text, words, point, mode: 'change', about, cancel });
    void tick().then(() => reveal());
  }

  function done(turn: Pending) {
    const i = queue.indexOf(turn);
    if (i === -1) return;
    queue.splice(i, 1);
    if (turn.about) onsent?.(turn.about);
  }
  function keepNote() {
    if (!s || !pending) return;
    const turn = pending;
    // Never submit an unrecognised direction as an edit a second time.
    s.edit((fb, changes) => ({ fb: addNote(fb, turn.point?.at ?? 0, turn.text), changes }));
    minutes = 0;
    done(turn);
    app.toast('ok', 'Kept as a note. The video has not changed.');
  }
  async function deliver(turn: Pending, confirmed = false) {
    if (turn.mode === 'ask') asking = turn;
    else sending = turn;
    const run = runRequestFor(profile, autonomy.level, app.caps.signoff);
    const body = sayBody(turn.text, turn.point?.at ?? null, turn.point?.id ?? null, run);
    try {
      const aboutBoard = turn.point?.id?.startsWith('board:');
      if (aboutBoard && (turn.mode === 'change' || (noService && !/^(why|explain)\b/i.test(turn.text)))) {
        changeBoard(turn.words ?? turn.text, turn.point);
        done(turn);
        return;
      }
      if (turn.mode === 'change') {
        if (!confirmed && seconds >= 60 && s && !active) {
          // Only count the steps downstream of a known change. Unknown directions
          // use the last whole run as an upper estimate, before any write.
          const parsed = await app.client.parseDirection(take, profile, { text: body.text, at: body.at, id: body.id }).catch(() => null);
          const stages = parsed?.changes.map(c => c.stage) ?? [];
          const duration = parsed?.refused ? 0 : stages.length === 1 && stages[0] ? cost(stages[0], s.run, s.lastSecs) ?? seconds : seconds;
          if (duration >= 60) {
            const pack = parsed?.understood ? await app.client.reviewPack(take, profile).catch(() => null) : null;
            unsure = parsed?.understood === false && !turn.about;
            understood = understoodLine(parsed, pack) || turn.text;
            minutes = Math.ceil(duration / 60);
            return;
          }
        }
      }
      turn.request_id ??= requestId();
      turn.sent = messages.length;
      const said = await app.client.say(take, { ...body, request_id: turn.request_id, mode: turn.mode, undo: turn.undo, words: turn.words, ...(during && active && turn.mode !== 'ask' ? { during } : {}) });
      if (said.waiting) {
        turn.held = said.waiting.id;
        void s?.live.refresh();
        return;
      }
      messages = appendPair(messages, said.message, said.reply);
      if (turn.undo) messages = messages.map(m => m.id === turn.undo ? { ...m, undoable: false } : m);
      done(turn);
      if (said.run) await onrun?.();
      if (turn.mode !== 'ask') {
        const changed = (turn.undo ? messages.find(m => m.id === turn.undo) : said.reply)?.decisions;
        await s?.loadFeedback(changed);
      }
    } catch {
      if (!queue.includes(turn)) {
        app.toast('info', 'Message delivered. Reload to see the latest edit.');
        return;
      }
      failed = turn;
      interrupted = false;
      app.toast('info', 'Could not send the message. Check the current edit and try again.');
    } finally {
      if (turn.mode === 'ask') asking = null;
      else sending = null;
    }
  }
  /** Put the caret in the box (a Change button, the D key in Review). */
  export function focus() { box?.focus(); }
  function cancel(i: number) {
    if (queue[i] === pending) minutes = 0;
    queue[i].cancel?.();
    queue.splice(i, 1);
    if (failed && !queue.includes(failed)) failed = null;
  }
</script>

<div class="scroll-wrap">
  <div class="scroll" bind:this={scroll} {onscroll}>
    <div class="log" aria-label="Conversation with the agent" role="log" aria-live="polite" bind:this={content}>
      {#if enabled && phase === 'loading'}
        <p class="quiet">Loading messages…</p>
      {:else if phase === 'error'}
        <div class="msg" role="alert"><p>Could not load messages.</p><details class="more"><summary>Details</summary>{problem}</details><button class="btn sm" onclick={load}>Try again</button></div>
      {:else if !rows.length && !filled && !queue.length}
        <p class="quiet">Say what to change, or ask about the edit.</p>
      {/if}
      {#each rows as row (row.key)}
        {#if row.item}
          {@render item?.(row.item)}
        {:else if row.message}
          {@const m = row.message}
          <div class="msg enter" class:you={m.from === 'you'} data-testid="thread-message">
            <p>{#if m.from === 'you'}{m.text}{:else if timed}{@render timed(plain(m.text))}{:else}{plain(m.text)}{/if}</p>
            {#if m.picks?.length && !readOnly}
              <div class="acts">
                {#each m.picks as pick}
                  <button class="btn sm" disabled={!s || s.changes.some(c => c.id === pick.id && removedSentences(c.fb).includes(pick.sid))}
                    onclick={() => removeSentence(pick)}>{pick.text || 'Sentence ' + pick.sid}</button>
                {/each}
              </div>
            {/if}
            {#if m.status === 'noted'}<small>Not applied · kept as a note</small>{/if}
            {#if (m.undoable && !readOnly) || m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
              <div class="acts">
                {#if m.undoable && !readOnly}
                  <button class="btn sm" disabled={queue.some(q => q.undo === m.id)} onclick={() => queue.push({ mode: 'undo', undo: m.id, text: 'Undo', point: null })}><Icon name="undo" size={14} />Undo</button>
                {/if}
                {#if m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
                  <details class="more"><summary>Details</summary><p>{m.text} {m.decisions?.join(', ')}</p>
                    {#if m.status === 'applied'}<small>Applied{m.rerun_from ? ' · re-runs from ' + stepInSentence(m.rerun_from) : ''}</small>{/if}
                  </details>
                {/if}
              </div>
            {/if}
          </div>
        {/if}
      {/each}
      {#if offered && board}
        {@const o = offered}
        <div class="msg you">{o.text}</div>
        <div class="msg enter"><p>{o.result.prompt}</p>
          <div class="acts">
            {#each o.result.options ?? [] as choice}
              <button class="btn sm" disabled={readOnly || board.busy} onclick={() => changeBoard(o.text, o.point, choice)}>{choice.say.replace(/^Removed /, 'Remove ').replace(/^Brought back /, 'Bring back ').replace(/^Chose /, 'Use ').replace(/^Turned /, 'Turn ')}</button>
            {/each}
            <button class="btn sm ghost" onclick={() => (offered = null)}>Cancel</button>
          </div>
        </div>
      {/if}
      {@render tail?.()}
      {#each queue as q, i}
        <div class="msg you">{q.words ?? q.text}
          {#if q === sending || q === asking}<small>Reading…</small>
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
          {#if failed}
            <p>{interrupted ? 'The page closed while this message was being sent. Send it again?' : 'Could not send. Try again when the project is free.'}</p>
          {:else if unsure}
            <p data-testid="understood">I can’t make that change yet. Keep it as a note?</p>
          {:else}
            <p data-testid="understood">{understood}</p>
            <p>Updating the video could take about {minutes} min. Make this change?</p>
          {/if}
          <div class="acts">
            {#if failed}<button class="btn sm" onclick={() => (failed = null)}>{interrupted ? 'Send again' : 'Try again'}</button>
            {:else if unsure}<button class="btn sm" disabled={!pending || s?.fbAvailable === false || s?.feedbackFailed} onclick={keepNote}>Keep as note</button>
            {:else}<button class="btn sm" disabled={!pending} onclick={() => { if (pending) { minutes = 0; void deliver(pending, true); } }}>Make change</button>{/if}
            <button class="btn sm ghost" onclick={() => cancel(failed ? queue.indexOf(failed) : pending ? queue.indexOf(pending) : 0)}>Cancel</button>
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
