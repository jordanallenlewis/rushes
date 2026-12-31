<script lang="ts" generics="T extends { key: string; time: number }">
  // The conversation with the agent: one log, newest at the bottom, and one box to talk in. The box decides by itself
  // whether a message is a question or a change; only a request phrased as a question ("could you cut the intro?")
  // makes it ask once: do it or explain it. The panel around it (AgentPanel) adds its own rows to the log, in time
  // order with the messages, and the tail that always sits at the bottom (questions, the choice being weighed).
  import { msg } from '../lib/locale';
  import { tick, untrack, type Snippet } from 'svelte';
  import { suggestions } from '../lib/noticeSources.svelte';
  import { suggestion, type Suggestion } from '../lib/suggest';
  import { app } from '../lib/app.svelte';
  import { autonomy, goesOnAsking, runRequestFor } from '../lib/autonomy.svelte';
  import { appendPair, sayBody } from '../lib/thread';
  import { estimate, intent, option, merge, nextTurn, plain, arrived, keepWaiting, readWaiting, type Answering, type Pending, type Point, understoodLine } from '../lib/conversation';
  import { reducedMotion } from '../lib/motion';
  import { cost } from '../lib/remedies';
  import { fmtTime } from '../lib/runModel';
  import type { Session } from '../lib/session.svelte';
  import type { ProfileRow, ThreadMessage } from '../lib/types';
  import { upTo, place, step as wordStep, TITLE_MOST } from '../lib/storyboard';
  import { stepInSentence } from '../lib/stepNames';
  import { whileVisible } from '../lib/whileVisible';
  import Icon from './Icon.svelte';
  import StyleBox from './StyleBox.svelte';
  import { styleIn } from '../lib/styleMention';

  let { take, profile, s, active = false, readOnly = false, onrun, items = [], join, item, tail, filled = false, examples = [], localExamples = [], answering = null, question, text = $bindable(''), blocking = $bindable(false), waiting = $bindable([]), matchTake, timed, onsent }: {
    take: string; profile: string; s?: Session; active?: boolean; readOnly?: boolean;
    onrun?: () => void | Promise<void>;
    /** the panel's own rows, placed among the messages by time */
    items?: T[]; item?: Snippet<[T]>;
    /** one row for two of them that follow each other, or null */
    join?: (last: T, row: T) => T | null;
    /** what always stays at the bottom of the log; `filled` says that it shows something */
    tail?: Snippet; filled?: boolean;
    examples?: string[]; localExamples?: string[];
    answering?: Answering | null; question?: Snippet; text?: string; blocking?: boolean;
    /** the questions whose answers wait in line; `onsent` says that one was delivered */
    waiting?: string[]; onsent?: (about: string) => void;
    timed?: Snippet<[string]>;
    matchTake?: (text: string) => boolean;
  } = $props();
  const enabled = $derived(!s || !!app.caps.thread);
  let messages = $state<ThreadMessage[]>([]);
  const missingFace = $derived(messages.filter(m => m.from === 'rushes' && m.text.includes('The face model was missing.')).at(-1));
  let face = $state<Suggestion | null>(null);
  $effect(() => {
    if (!missingFace || !app.caps.readiness || readOnly) return;
    let current = true;
    app.client.readiness('local').then(report => {
      if (current) face = suggestion(report, ['yunet', 'mediapipe-face-detector'], {}, Date.now() / 1000);
    }).catch(() => {});
    return () => { current = false; face = null; };
  });
  let phase = $state<'loading' | 'ready' | 'error'>('loading');
  let problem = $state('');
  let replyId = $state('');
  const kept = untrack(() => readWaiting(take, profile));
  let queue = $state<Pending[]>(kept.queue);
  /** a request phrased as a question, waiting for "do it" or "explain it" */
  let undecided = $state(kept.undecided);
  let sending = $state<Pending | null>(null);
  let failed = $state<Pending | null>(null);
  let interrupted = $state(false);
  let minutes = $state<number | 'unknown'>(0);
  let unsure = $state(false);
  let taste = $state(''); // a #taste for the whole project, waiting for its yes
  // The list includes the local copy made for each shared taste the person added.
  let installed: Promise<ProfileRow[]> | undefined;
  function profiles() {
    return installed ??= app.client.profiles().catch(e => { installed = undefined; throw e; });
  }
  let understood = $state(''); // one line: what was read in the request, where, and what it does to the length
  let scroll = $state<HTMLElement>();
  let content = $state<HTMLElement>();
  let box = $state<HTMLTextAreaElement>();
  let following = true;
  let fresh = $state(false);
  let noService = $state(false); let offHere = $state(false);
  const hint = $props.id();
  const rows = $derived(merge(items, messages, join));
  const seconds = $derived(s ? estimate(s.run, s.lastSecs) : 0);
  const point = $derived(s?.point);
  const board = $derived(s?.board);
  // After a reload, a change waits until the page knows whether a run is going (and a storyboard change, for its board).
  const unknown = $derived(!!kept.queue.length && !!s && (!s.runKnown || (!!queue[0]?.point?.part && !board?.now)));
  const during = $derived(!!app.caps.live_edit && !!s);
  const pending = $derived(nextTurn(queue, active || unknown || !!board?.busy, !!sending || phase !== 'ready' || !!failed, during && !unknown && !board?.busy));
  const said = $derived(messages.length + queue.length > 0 || !!undecided);
  const confirm = $derived(!!undecided || !!minutes || !!taste || !!failed);
  const target = $derived(!confirm && !point && answering?.id === replyId ? answering : null);
  const choice = $derived(!point && !confirm && answering ? option(text, answering.options) : undefined);
  const willAsk = $derived(!target && !choice && intent(styleIn(text)?.without ?? text) === 'ask');
  $effect(() => { blocking = confirm; });
  $effect(() => { waiting = queue.flatMap(q => q.about ?? []); });
  $effect(() => keepWaiting(take, profile, { queue, undecided }));
  $effect(() => { if (s) s.unsent = queue.filter(q => !q.held).length + Number(!!undecided); });
  $effect(() => { if (point || answering?.id !== replyId) replyId = ''; });
  const local = $derived(noService && !target && !readOnly);
  // Offer the directions this selection accepts without requiring anyone to type the English request.
  const tries = $derived.by(() => {
    if (!enabled || readOnly || text || answering || confirm || phase !== 'ready') return [];
    if (!point) return said ? [] : (local ? localExamples : examples).slice(0, 2);
    if (point.part) {
      const part = board?.now?.parts.find(p => p.id === point?.part);
      return !part ? [] : !part.keep ? ['Put this back'] : ['Shorten this part', 'Start with this'];
    }
    const kind = point.id?.split(':')[0];
    if (kind === 'removed') return ['Put this back'];
    if (kind === 'caption') return ['Put the captions at the top', 'Put the captions at the bottom'];
    if (kind === 'graphic' || kind === 'broll') return ['1 second longer', 'Remove this'];
    if (kind === 'cut') return ['1 second longer', '1 second shorter'];
    return [];
  });
  export function writeAnswer(id: string) {
    if (s) s.point = null;
    replyId = id;
    void tick().then(() => box?.focus());
  }

  async function load() {
    if (!enabled) return;
    phase = 'loading';
    try {
      messages = (await app.client.thread(take)).messages;
      if (!sending && !failed) {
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
      offHere = !!data.own && data.none.in_use;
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
      board?.edit(upTo(clean + '\n' + description, 200), values);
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

  // A refresh while someone types must not give the same numbers new meanings.
  const shown = () => board?.now && board.answer?.rev ? { rev: board.answer.rev, ops: board.operations.length } : undefined;
  let draftBoard = $state<Pending['board']>();
  $effect(() => {
    if (!text) draftBoard = undefined;
    else draftBoard ??= untrack(shown);
  });

  function reference(mode: 'ask' | 'change', at: Point | null | undefined): Point | null {
    return board && mode === 'ask' ? { at: at?.at ?? 0, id: 'board:' + (at?.part ?? '') } : at ?? null;
  }
  function submit() {
    const clean = text.trim();
    if (!clean || readOnly) return;
    const offered = choice;
    const reply = target ?? (offered ? answering : null);
    const mode = intent(styleIn(clean)?.without ?? clean);
    text = '';
    if (reply) {
      replyId = '';
      reply.send(offered ?? clean, clean);
      void tick().then(() => reveal());
      return;
    }
    if (!styleIn(clean) && !point && !confirm && matchTake?.(clean)) return;
    if (mode === 'unsure') undecided = { text: clean, point: point ?? null, board: draftBoard };
    else queue.push({ text: clean, point: reference(mode, point), mode, board: mode === 'change' ? draftBoard : undefined });
    if (s && !(s.review && point?.id)) s.point = null;
  }
  function decide(mode: 'ask' | 'change') {
    if (!undecided) return;
    queue.push({ text: undecided.text, point: reference(mode, undecided.point), mode, board: mode === 'change' ? undecided.board : undefined });
    undecided = null;
  }

  $effect(() => {
    const turn = pending;
    if (turn && !minutes && !taste) untrack(() => void deliver(turn));
  });

  export function request(text: string, words: string, point: Point | null, about: string, cancel: () => void) {
    queue.push({ text, words, point, mode: 'change', about, cancel, board: point?.id === 'board:' ? draftBoard ?? shown() : undefined });
    void tick().then(() => reveal());
  }

  function done(turn: Pending) {
    queue.splice(queue.indexOf(turn), 1);
    if (turn.about) onsent?.(turn.about);
  }
  function askTaste(name: string) {
    taste = name;
    if (box?.form?.contains(document.activeElement)) void tick().then(() => reveal(true));
  }
  async function deliver(turn: Pending, confirmed = false, confirmedTaste?: string) {
    sending = turn;
    const run = goesOnAsking(runRequestFor(profile, autonomy.level, app.caps.signoff), s?.run.waitsFor, app.caps.signoff);
    const body = sayBody(turn.text, turn.point?.at ?? null, turn.point?.id ?? null, run);
    try {
      if (turn.mode === 'change') {
        const tag = styleIn(turn.text);
        const tastes = tag?.name ? await profiles().catch(() => null) : null;
        const known = !!tag && !!tastes?.some(p => p.name === tag.name) && !styleIn(tag.without);
        if (tag && known && tag.whole && !confirmed && tag.name !== profile && !turn.point?.part) {
          askTaste(tag.name);
          return;
        }
        if (!known && changeBoard(turn.text, turn)) { // "this" is the selected part; the rest is read by the server
          queue.splice(queue.indexOf(turn), 1);
          return;
        }
        if (turn.board && !known) {
          await board?.sent;
          turn.sent = messages.length;
          const said = await app.client.say(take, {
            profile, text: turn.text, words: turn.words, mode: 'change', id: 'board:' + (turn.point?.part ?? ''), board: turn.board,
          });
          if (!('confirm_style' in said) && !said.elsewhere) {
            messages = appendPair(messages, said.message, said.reply);
            done(turn);
            await board?.refresh();
            return;
          }
          turn.board = turn.sent = undefined;
        }
        const held = s?.run.waitsFor?.waits_for === 'signoff';
        if (!confirmed && s && !active && (seconds >= 60 || held) && !(known && tag?.whole)) {
          // The estimate is of the change itself, without the taste's name.
          const parsed = await app.client.parseDirection(take, profile, known && tag ? { ...body, text: tag.without } : body).catch(() => null);
          let duration = parsed?.effect?.seconds ?? null;
          // Older servers have no estimate. Only a complete run can supply one.
          if (!held && parsed?.effect === undefined) {
            const stages = parsed?.changes.map(c => c.stage) ?? [];
            duration = stages.length === 1 && stages[0] ? cost(stages[0], s.run, s.lastSecs) ?? seconds : seconds;
          }
          if (!parsed?.refused && (duration === null ? run.no_signoff || seconds >= 60 : duration >= 60)) {
            const pack = parsed?.understood ? await app.client.reviewPack(take, profile).catch(() => null) : null;
            understood = understoodLine(parsed, pack);
            minutes = duration === null ? 'unknown' : Math.ceil(duration / 60);
            unsure = parsed?.understood === false; // the server reads it again and may find a change
            return;
          }
        }
      }
      turn.sent = messages.length;
      const said = await app.client.say(take, { ...body, mode: turn.mode, undo: turn.undo, words: turn.words, ...(during && active && turn.mode !== 'ask' ? { during } : {}), ...(confirmedTaste ? { confirm_style: confirmedTaste } : {}) });
      if ('confirm_style' in said) {
        turn.sent = undefined;
        askTaste(said.confirm_style);
        return;
      }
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
    } catch {
      if (!queue.includes(turn)) {
        app.toast('info', 'Message delivered. Reload to see the latest edit.');
        return;
      }
      failed = turn;
      interrupted = false;
      app.toast('info', 'Could not send the message. Check the current edit and try again.');
    } finally { sending = null; }
  }
  function approve() {
    if (failed) { failed = null; return; }
    if (!pending) return;
    const name = taste || undefined;
    minutes = 0;
    taste = '';
    if (name) focus();
    void deliver(pending, true, name);
  }
  /** Put the caret in the box (a Change button, the D key in Review). */
  export function focus() { box?.focus(); }
  function cancel(i: number) {
    queue[i].cancel?.();
    queue.splice(i, 1);
    if (failed && !queue.includes(failed)) failed = null;
    if (!i) { if (taste) focus(); minutes = 0; taste = ''; }
  }
</script>

<div class="scroll-wrap">
  <div class="scroll" bind:this={scroll} {onscroll}>
    <div class="log" aria-label="Conversation with the agent" role="log" aria-live="polite" bind:this={content}>
      {#if enabled && phase === 'loading'}
        <p class="quiet">Loading messages…</p>
      {:else if phase === 'error'}
        <div class="msg" role="alert"><p>Could not load messages.</p><details class="more"><summary>Details <Icon name="chevron-down" size={12} /></summary>{problem}</details><button class="btn sm" onclick={load}>Try again</button></div>
      {:else if !rows.length && !filled && !queue.length}
        <p class="quiet">{local ? msg('request.direct') : msg('request.ask')}</p>
      {/if}
      {#each rows as row (row.key)}
        {#if row.item}
          {@render item?.(row.item)}
        {:else if row.message}
          {@const m = row.message}
          {@const off = !!m.op && !!board?.state.undone.includes(m.op)}
          <div class="msg enter" class:you={m.from === 'you'} data-testid="thread-message">
            <p class:off>{#if m.from === 'you'}{m.text}{:else if timed}{@render timed(plain(m.text))}{:else}{plain(m.text)}{/if}</p>
            {#if m.status === 'noted'}<small>Not applied · kept as a note</small>{/if}
            {#if m.op && board?.now}
              <div class="acts"><button class="btn sm" disabled={readOnly} onclick={() => off ? board?.putBack(m.op!) : s?.undoOnBoard(m.op!)}>{off ? 'Put back' : 'Undo'}</button></div>
            {:else if (m.undoable && !readOnly) || m.status || (m.from !== 'you' && plain(m.text) !== m.text)}
              <div class="acts">
                {#if m === missingFace && face}
                  <button class="btn sm" title={face.detail} onclick={() => { if (face) void suggestions.download(face); face = null; }}>Download face model</button>
                {/if}
                {#if m.undoable && !readOnly}
                  <button class="btn sm" disabled={queue.some(q => q.undo === m.id)} onclick={() => queue.push({ mode: 'undo', undo: m.id, text: 'Undo', point: null })}><Icon name="undo" size={14} />Undo</button>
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
      {#each queue as q, i}
        <div class="msg you">{q.words ?? q.text}
          {#if q === sending}<small>Reading…</small>
          {:else if q.held}<small>The run picks this up</small>
          {:else if q.why}<small>Not applied: {q.why}</small><button class="btn sm ghost" onclick={() => cancel(i)}>Dismiss</button>
          {:else if q !== failed && (i || (!minutes && !taste))}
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
      {#if !undecided && (failed || minutes || taste)}
        <div class="msg enter" tabindex="-1" data-question data-testid="agent-question">
          {#if !failed && !taste && (understood || unsure)}<p data-testid="understood">{understood || 'I could not tell yet what to change. I will read it again when you go ahead.'}</p>{/if}
          <p>{failed ? interrupted ? 'The page closed while this message was being sent. Send it again?' : 'Could not send. Try again when the project is free.' : taste ? `Apply #${taste} to the whole project? Rushes will remake the parts this taste changes.` : minutes === 'unknown' ? 'The run time is unknown. Make this change?' : unsure ? `If this changes the edit, updating the video could take about ${minutes} min. Go ahead?` : `Updating the video could take about ${minutes} min. Make this change?`}</p>
          <div class="acts">
            <button class="btn sm" onclick={approve}>{failed ? interrupted ? 'Send again' : 'Try again' : taste ? 'Apply taste' : unsure ? 'Go ahead' : 'Make change'}</button>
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
    {#if readOnly}<small>Choose an installed taste to send messages.</small>{/if}
    {#if local}
      <small id={hint}>
        {board ? msg('request.board') : msg('request.edit')}
        {offHere ? msg('request.taste') : msg('request.settings')}
      </small>
    {/if}
    {#if enabled && active && !during}<small>Changes wait until this run ends</small>{/if}
    {#if point}
      {@const label = point.label && point.id && !point.part ? point.label + ', ' + fmtTime(point.at) : point.label ?? fmtTime(point.at)}
      <button class="chip" type="button" aria-label="Remove reference to {label}" onclick={() => { if (s) s.point = null; box?.focus(); }}><span>About {label}</span><Icon name="x" size={12} /></button>
    {:else if target}
      <button class="chip" type="button" aria-label="Cancel reply" onclick={() => { replyId = ''; box?.focus(); }}><span>Answering: {target.label}</span><Icon name="x" size={12} /></button>
    {/if}
    <StyleBox bind:box bind:text enabled={enabled && !readOnly} {profiles} {submit}
      describedby={local ? hint : undefined} placeholder={local ? msg('request.change') : msg('request.either')} />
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
  .off { color: var(--c-muted); text-decoration: line-through; }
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
