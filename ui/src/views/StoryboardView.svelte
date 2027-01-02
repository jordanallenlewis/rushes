<script lang="ts">
  // The storyboard (#849): the video as Rushes would make it, before anything is rendered. Watch it, change it, undo it.
  // The picture is a sketch drawn from the light copies; every change shows in it at once.
  import { msg } from '../lib/locale';
  import { onMount, tick } from 'svelte';
  import BeatPanel from '../components/BeatPanel.svelte';
  import BoardHistory from '../components/BoardHistory.svelte';
  import BoardLanguage from '../components/BoardLanguage.svelte';
  import BoardStrip from '../components/BoardStrip.svelte';
  import FindFootage from '../components/FindFootage.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import ThinBar from '../components/ThinBar.svelte';
  import Icon from '../components/Icon.svelte';
  import { autonomy } from '../lib/autonomy.svelte';
  import { app } from '../lib/app.svelte';
  import { createBoardPlayer, type BoardPlayer } from '../lib/boardPlayer';
  import { BoardSession } from '../lib/boardSession.svelte';
  import { commands } from '../lib/commands.svelte';
  import { undoes } from '../lib/editLog';
  import { reducedMotion } from '../lib/motion';
  import OwnTranscript from '../components/start/OwnTranscript.svelte';
  import { shell } from '../lib/shell.svelte';
  import { fmtBytes } from '../lib/home';
  import { leftText } from '../lib/uploads.svelte';
  import { approveLabel, clock, edgeText, nearestLine, type EdgeNote, heard, nameOf, partOf, place, playBoard, promiseOf, seconds, step, TITLE_MOST, type LanguageChoice, type Offer, type Part, whyAgain } from '../lib/storyboard';

  let { s, take, profile, readOnly = false, onbuild }: { s?: import('../lib/session.svelte').Session; take: string; profile: string; readOnly?: boolean; onbuild?: () => Promise<void> } = $props();
  // svelte-ignore state_referenced_locally
  const b = new BoardSession(app.client, take, profile);
  $effect(() => {
    if (!s) return;
    s.board = b;
    return () => { if (s) s.board = null; };
  });
  $effect(() => {
    if (!b.doc) return;
    const svg = b.colours.mount(document.body);
    return () => svg.remove();
  });
  let selected = $state<string | null>(null);
  /** The part footage is looked for. */
  let finding = $state<string | null>(null);
  let pane = $state<'part' | 'out' | 'history'>('part');
  let time = $state(0);
  let playing = $state(false);
  let starting = $state(false);
  /** A phone: the part that is folded out. Playing moves on from part to part, but folds nothing. */
  let unfolded = $state<string | null>(null);
  let screen = $state<HTMLElement>();
  let playButton = $state<HTMLButtonElement>();
  let player = $state.raw<BoardPlayer | null>(null);

  const kept = $derived((b.now?.parts ?? []).filter((p) => p.keep));
  const out = $derived((b.now?.parts ?? []).filter((p) => !p.keep));
  const play_ = $derived(b.doc && b.now && b.answer ? playBoard(b.doc, b.now, b.answer, b.media, heard(b.entries)) : null);
  const part = $derived(b.now?.parts.find((p) => p.id === selected) ?? kept[0] ?? null);
  const missing = $derived(kept.filter((p) => b.beats.get(p.id)?.seen?.kind === 'missing'));
  const ofStyle = $derived(b.offers.filter((o) => o.of === 'style'));
  const ofFolder = $derived(b.offers.filter((o) => o.of === 'folder'));
  /** Go to the next part one of these belongs on; a file without a place shows on every part. */
  function toOffer(rows: Offer[]) {
    const ids = kept.filter((p) => rows.some((o) => o.part === p.id)).map((p) => p.id);
    const id = ids[(ids.indexOf(selected ?? '') + 1) % ids.length] ?? part?.id;
    if (!id) return;
    if (shell.phone) unfolded = id;
    select(id);
  }
  const ratio = $derived(play_ ? play_.width / play_.height : 16 / 9);
  const promise = $derived(b.doc && b.now ? promiseOf(b.doc, b.now.title) : null);
  const general = $derived(autonomy.level === 'hands-off' || b.strategy ? [] // the conversation asks them
    : (b.doc?.questions ?? []).filter((q) => !q.beat || b.beats.get(b.doc!.beats[q.beat - 1]?.id ?? '')?.seen?.kind !== 'missing'));
  const last = $derived(b.operations.find((r) => r.op === b.steps.undo));
  const undoKeys = $derived(commands.shown('board.undo', 'Mod+Z'));
  const redoKeys = $derived(commands.shown('board.redo', 'Mod+Shift+Z'));

  // ---- the picture ----
  let loaded = '';
  $effect(() => {
    if (!screen || player) return;
    const p = createBoardPlayer(screen);
    p.on((s) => {
      time = s.time;
      playing = s.playing;
      if (s.playing) {
        const now = [...kept].reverse().find((k) => k.from <= s.time + 0.02);
        if (now && now.id !== selected) selected = now.id;
      }
    });
    player = p;
  });
  $effect(() => {
    if (!player || !play_) return;
    const text = JSON.stringify(play_); // the same board read again changes nothing on screen
    if (text === loaded) return;
    loaded = text;
    player.load(play_);
  });
  // a part begins under the blend from the one before it: show it where it is whole, and play it from its beginning
  let cued: { at: number; from: number } | null = null;
  const beginning = (p: Part) => {
    const join = kept[(p.n ?? 1) - 2]?.join;
    return p.from + (join && join !== 'cut' && join !== 'none' ? Math.min(0.45, p.s / 3) : 0.01);
  };
  function show(p: Part | undefined, near: 'start' | 'end' = 'start') {
    if (!p) return;
    if (!p.keep) return;
    const live = player?.playing;
    const at = near === 'end' ? Math.max(p.from, p.from + p.s - (live ? 1.2 : 0.04)) : live ? p.from : beginning(p);
    player?.seek(at);
    cued = near === 'end' ? { at, from: Math.max(p.from, p.from + p.s - 1.5) } : { at, from: p.from };
  }
  function toggle() {
    if (!player) return;
    if (player.playing) return player.pause();
    if (cued && Math.abs(player.time - cued.at) < 0.001) player.seek(cued.from);
    cued = null;
    void player.play();
  }
  function select(id: string) {
    if (s) s.point = { part: id, at: b.now?.parts.find(p => p.id === id)?.from ?? 0, label: b.names[id] };
    selected = id;
    pane = 'part';
    show(b.now?.parts.find((p) => p.id === id));
  }
  async function unfold(id: string, row: HTMLElement) {
    unfolded = unfolded === id ? null : id;
    select(id);
    await tick();
    if (unfolded) row.scrollIntoView({ block: 'start', behavior: reducedMotion() ? 'auto' : 'smooth' });
  }
  const neighbour = (by: number) => {
    const i = kept.findIndex((p) => p.id === part?.id);
    const to = kept[i < 0 ? 0 : Math.min(kept.length - 1, Math.max(0, i + by))];
    if (to) select(to.id);
  };

  // ---- edits ----
  const find = (id: string) => b.now?.parts.find((p) => p.id === id);
  const named = (id: string) => `“${nameOf(b.beats.get(id)!)}”`;
  /** The picture has to be the new one before anybody looks: the player gets the board now, not with the next effect. */
  function fresh() {
    if (!player || !play_) return;
    loaded = JSON.stringify(play_);
    player.load(play_);
  }
  function remove(id: string) {
    if (kept.length < 2) return;
    const i = kept.findIndex((p) => p.id === id);
    b.edit(`Removed ${named(id)}`, { [`beats/${id}/keep`]: { keep: false } });
    fresh();
    selected = (kept[i] ?? kept[i - 1])?.id ?? null;
    show(find(selected ?? ''));
  }
  function bringBack(id: string) {
    b.edit(`Brought back ${named(id)}`, { [`beats/${id}/keep`]: { keep: true } });
    fresh();
    select(id);
  }
  function moveTo(id: string, to: number) {
    b.edit(`Moved ${named(id)} to place ${to + 1}`, Object.fromEntries(Object.entries(place(b.now!.parts, id, to)).map(([k, rank]) => [`order/${k}`, { rank }])));
    fresh();
    select(id);
  }
  function repairOpening(note: EdgeNote) {
    if (!note.near || !b.now) return;
    const { id, t } = note.near;
    b.settle(); // keep an unfinished trim and the repair separately undoable
    if (note.id === id) {
      trimTo(id, 'start', t, true);
    } else {
      const set: Record<string, unknown> = {};
      for (const [key, rank] of Object.entries(place(b.now.parts, id, 0))) set[`order/${key}`] = { rank };
      if (!find(id)?.keep) set[`beats/${id}/keep`] = { keep: true };
      if (find(id)?.t0 !== t) set[`beats/${id}/start`] = { t0: t };
      b.edit(msg('board.started', { part: named(id) }), set);
      fresh();
    }
    if (shell.phone) unfolded = id;
    select(id);
    void tick().then(() => playButton?.focus({ preventScroll: true }));
  }
  function moveBy(id: string, by: number) {
    const to = kept.findIndex((p) => p.id === id) + by;
    if (to >= 0 && to < kept.length) moveTo(id, to);
  }
  function trimTo(id: string, side: 'start' | 'end', t: number, done: boolean) {
    selected = id;
    b.shorten(id, side, t, null);
    if (done) b.settle();
    fresh();
    show(find(id), side);
  }
  function trimBy(id: string, side: 'start' | 'end', by: -1 | 1) {
    const p = find(id);
    const t = p?.keep ? step(b.beats.get(id)!, b.answer!.words[id], p, side, by) : null;
    if (t === null) return;
    b.shorten(id, side, t);
    fresh();
    show(find(id), side);
  }
  /** After an undo or redo the picture goes to where something changed. */
  function changed(op: string | null, act: () => void) {
    let row = b.operations.find((r) => r.op === op);
    while (row && 'undo' in row) { const back = undoes(row); row = b.operations.find((r) => back.includes(r.op)); }
    act();
    fresh();
    const id = row && partOf(row);
    if (!id) return;
    if (find(id)?.keep) { selected = id; show(find(id)); }
    else if (selected === id) { selected = kept[0]?.id ?? null; show(kept[0]); }
  }
  const undo = (op = b.steps.undo) => { b.settle(); const target = op ?? b.steps.undo; changed(target, () => (s ? s.undoOnBoard(target) : b.undo(target))); };
  const redo = () => { b.settle(); changed(b.steps.redo, () => b.redo()); };

  // ---- the approval ----
  const approval = $derived(app.caps.storyboard_approval ? b.answer?.approval : undefined);
  const approved = $derived(approval?.state === 'approved' && b.settled && !b.draft);
  let deciding = $state(false);
  const deciding_ = $derived(!!approval && !approved && !b.busy && !readOnly);
  const canApprove = $derived(deciding_ && !deciding && !s?.active && !b.approvalHold);
  async function approve() {
    if (!canApprove) return;
    deciding = true;
    try {
      if (await b.approve() === true) await onbuild?.();
    } catch (e) { app.error(e, 'Build did not start'); } finally { deciding = false; }
  }
  async function takeBack() { try { await b.withdraw(); } catch (e) { app.error(e, 'Could not take it back'); } }

  let titleText = $state('');
  let titleOn = $state(false);
  $effect(() => { if (!titleOn) titleText = b.now?.title ?? ''; });
  function saveTitle() {
    titleOn = false;
    const text = titleText.replace(/\s+/g, ' ').trim();
    if (text && text !== b.now?.title) b.edit(`Changed the title to “${text}”`, { title: text });
    titleText = b.now?.title ?? '';
  }
  function titleKey(e: KeyboardEvent) {
    if (e.key === 'Enter') { e.preventDefault(); (e.currentTarget as HTMLElement).blur(); }
    else if (e.key === 'Escape') { titleText = b.now?.title ?? ''; (e.currentTarget as HTMLElement).blur(); }
  }

  async function make(silent = false, language?: LanguageChoice) {
    starting = true;
    try { await b.make(silent, language); } catch (e) { app.error(e, 'Could not start'); } finally { starting = false; }
  }
  async function stop() { try { await b.stop(); } catch (e) { app.error(e, 'Could not stop'); } }
  const STEPS: Record<string, string> = {
    'speech-model': 'Getting the speech model', files: 'Looking at your files', reading: 'Watching and listening to your footage', 'sketch-pictures': 'Laying out a first version', read: 'Laying out a first version',
    sketch: 'Finding the story and the reasons', story: 'Checking its own work', done: 'Nearly there',
  };
  const doing = $derived(STEPS[b.making?.step ?? 'files']);
  const needsModel = $derived(b.making?.needs === 'speech-model');
  const asked = $derived((typeof b.entries.brief === 'string' ? b.entries.brief : (b.answer?.brief ?? '')).trim()); // what the person said the video should be
  let askedOpen = $state(false); let askedText = $state<HTMLElement>(); let cut = $state(false);
  $effect(() => { // whether the two lines hold all of it: only then is there nothing more to open
    if (!askedText || !asked) return;
    const el = askedText; const see = new ResizeObserver(() => { if (!askedOpen) cut = el.scrollHeight > el.clientHeight + 1; });
    see.observe(el);
    return () => see.disconnect();
  });
  /** How far the speech model is, while the storyboard waits for it. */
  const fetching = $derived(b.making?.step === 'speech-model' ? b.making.waits : null);
  async function pauseSpeech() {
    try { await app.client.pauseSpeech(profile, !fetching?.paused); }
    catch (e) { app.error(e, 'Could not change the speech download'); }
  }
  $effect(() => { shell.doing = b.busy ? 'Making the storyboard' : needsModel ? 'Needs the speech model' : null; return () => { shell.doing = null; }; });
  const trouble = $derived(b.making?.state === 'failed' ? b.making.error : (b.answer?.problem ?? ''));
  const thumb = $derived.by(() => {
    const t = promise?.thumbnail;
    const f = t && b.answer?.files[t.file];
    return t && f ? { url: b.media.still(f.key, t.time), filter: b.colours.filter(f.key), idea: t.idea } : null;
  });

  onMount(() => {
    b.open();
    const settle = () => b.settle();
    window.addEventListener('pagehide', settle);
    const ready = () => !!b.now;
    const on = () => ready() && !!part?.keep;
    const unbind = commands.register([
      { id: 'board.play', title: 'Play or pause', group: 'Storyboard', keys: 'Space / K', icon: 'play', hint: 'Play', when: ready, run: toggle },
      { id: 'board.previous', title: 'Previous part', group: 'Storyboard', keys: 'ArrowLeft', icon: 'chevron-left', when: ready, run: () => neighbour(-1) },
      { id: 'board.next', title: 'Next part', group: 'Storyboard', keys: 'ArrowRight', icon: 'chevron-right', when: ready, run: () => neighbour(1) },
      { id: 'board.remove', title: 'Remove the part, or bring it back', group: 'Storyboard', keys: 'Delete / Backspace', icon: 'trash', hint: 'Remove', when: () => ready() && !!part, run: () => (part!.keep ? remove(part!.id) : bringBack(part!.id)) },
      { id: 'board.earlier', title: 'Move the part earlier', group: 'Storyboard', keys: 'Alt+ArrowLeft', icon: 'back', when: on, run: () => moveBy(part!.id, -1) },
      { id: 'board.later', title: 'Move the part later', group: 'Storyboard', keys: 'Alt+ArrowRight', icon: 'next', when: on, run: () => moveBy(part!.id, 1) },
      { id: 'board.end-earlier', title: 'End the part one word earlier', group: 'Storyboard', keys: 'Shift+ArrowLeft', aliases: ['shorten', 'trim', 'cut'], when: on, run: () => trimBy(part!.id, 'end', -1) },
      { id: 'board.end-later', title: 'End the part one word later', group: 'Storyboard', keys: 'Shift+ArrowRight', aliases: ['lengthen'], when: on, run: () => trimBy(part!.id, 'end', 1) },
      { id: 'board.start-earlier', title: 'Start the part one word earlier', group: 'Storyboard', keys: 'Alt+Shift+ArrowLeft', aliases: ['lengthen'], when: on, run: () => trimBy(part!.id, 'start', -1) },
      { id: 'board.start-later', title: 'Start the part one word later', group: 'Storyboard', keys: 'Alt+Shift+ArrowRight', aliases: ['shorten', 'trim', 'cut'], when: on, run: () => trimBy(part!.id, 'start', 1) },
      { id: 'board.undo', title: 'Undo', group: 'Storyboard', keys: 'Mod+Z / U', icon: 'undo', menu: 'Edit', hint: true, when: () => !!b.steps.undo || !!b.draft, run: () => undo() },
      { id: 'board.redo', title: 'Redo', group: 'Storyboard', keys: 'Mod+Shift+Z / Mod+Y', icon: 'redo', menu: 'Edit', when: () => !!b.steps.redo, run: redo },
      { id: 'board.history', title: 'Show or hide the history', group: 'Storyboard', keys: 'H', icon: 'clock', aliases: ['changes'], when: ready, run: () => (pane = pane === 'history' ? 'part' : 'history') },
      { id: 'board.approve', title: 'Approve the storyboard and build', group: 'Storyboard', icon: 'check', aliases: ['render', 'accept'], when: () => canApprove, run: () => void approve() },
      { id: 'board.make', get title() { return b.doc ? 'Make the storyboard again' : 'Make the storyboard'; }, group: 'Storyboard', icon: 'spark', when: () => !b.busy && !readOnly, run: () => void make() },
    ], 'view');
    return () => { unbind(); window.removeEventListener('pagehide', settle); b.settle(); b.close(); player?.destroy(); };
  });
</script>

{#snippet panel(id: string, head: boolean)}
  <BeatPanel {b} {id} {head} {readOnly} onundo={undo} onremove={remove} onback={bringBack} onmove={moveBy} onstep={trimBy} onfootage={app.caps.upload && app.caps.new_take ? () => app.go({ view: 'new', take, profile, section: 'footage' }) : undefined} onfind={app.caps.footage && !readOnly ? (x) => (finding = x) : undefined} />
{/snippet}
{#snippet leftOut()}
  {#if out.length}
    <ul class="outs">
      {#each out as p (p.id)}
        {@const beat = b.beats.get(p.id)!}
        <li class:on={p.id === selected}>
          <div><p>{beat.heard.text || nameOf(beat)}</p><small>{seconds(p.s)}. {beat.keep || !beat.why ? 'You removed it.' : beat.why[0].toUpperCase() + beat.why.slice(1)}</small></div>
          <button class="btn sm" aria-label="Bring back: {nameOf(beat)}" onclick={() => bringBack(p.id)}>Bring back</button>
        </li>
      {/each}
    </ul>
  {:else}<p class="muted">Everything is in the video. What you remove waits here, and one press brings it back.</p>{/if}
{/snippet}
{#snippet decision()}
  {#if approval && deciding_}
    <div class="decide">
      <button class="btn primary" data-command="board.approve" disabled={!canApprove} onclick={approve}>{approveLabel(approval)}</button>
      <p class="muted">
        {#if b.approvalHold}{b.approvalHold}
        {:else if s?.active}A run is going. Approve when it is done, or stop it first.
        {:else if approval.state === 'changed'}{whyAgain(approval)}
        {:else if Object.keys(b.answer?.plugins ?? {}).length}Choosing a plugin makes a preview. Rushes makes the full video once you approve these parts.
        {:else}Rushes makes the full video from these parts. Nothing is rendered before you approve them.{/if}
      </p>
      {#if b.settled && b.answer?.board.adapted?.length}
        <details class="adapted" open={b.answer.board.adapted.length < 5}>
          <summary>What changes so that Rushes can make it</summary>
          <ul>{#each b.answer.board.adapted as row, i (i)}<li>{row.what}</li>{/each}</ul>
        </details>
      {/if}
    </div>
  {:else if approval && approved}
    <div class="decide"><p class="approved"><Icon name="check" />{approval.by === 'profile' ? 'Approved by your taste' : approval.by === 'agent' ? 'Approved by your AI agent' : 'Approved'}{#if !readOnly}<button class="btn sm ghost" disabled={!!s?.active} onclick={takeBack}>Take it back</button>{/if}</p></div>
    {#if b.approvalHold}<p class="decide muted">{b.approvalHold}</p>{/if}
  {/if}
{/snippet}
{#snippet wish()}
  {#if asked}<div class="asked" class:whole={askedOpen}><span class="muted">You asked for</span><p data-testid="asked" bind:this={askedText}>{asked}</p>{#if askedOpen || cut}<button class="btn sm ghost" aria-expanded={askedOpen} onclick={() => (askedOpen = !askedOpen)}>{askedOpen ? 'Less' : 'All of it'}</button>{/if}{#if app.caps.start && !readOnly}<a class="btn sm ghost" href="#/new/{encodeURIComponent(take)}">Change</a>{/if}</div>{/if}
{/snippet}
{#snippet progress()}
  <div class="doing" role="status"><span class="spin" aria-hidden="true"></span><span>{doing}</span><button class="btn sm ghost" onclick={stop}>Stop</button></div>
{/snippet}

{#if !b.loaded}
  <div class="board" aria-busy="true"><div class="screen-wrap"><div class="skeleton stand"></div></div></div>
{:else if b.failed && !b.doc}
  <div class="centre"><EmptyState icon="warn" title="The storyboard could not be read"><p>{b.failed}</p><button class="btn" onclick={() => b.refresh()}>Try again</button></EmptyState></div>
{:else if !b.doc && b.busy}
  <!-- nothing to show yet: what is being read, file by file -->
  <div class="centre reading">
    <div class="read">
      <h1>{doing}</h1>
      {#if b.making?.step === 'speech-model'}
        <ThinBar label="The speech model on its way" done={fetching?.done} total={fetching?.total} paused={fetching?.paused} />
        <p class="muted num">{fetching?.paused ? 'Download paused. ' : fetching?.total ? `${fmtBytes(fetching.done ?? 0)} of ${fmtBytes(fetching.total ?? 0)}${fetching.left != null ? `, ${leftText(fetching.left)}` : ''}. ` : ''}This is needed once. The storyboard starts by itself after it. Your footage stays where it is.</p>
        {#if fetching}<button class="btn" onclick={pauseSpeech}>{fetching.paused ? 'Resume' : 'Pause'}</button>{/if}
      {:else}<p class="muted">The first parts show up here as soon as there are any.</p>{/if}
      <ul>
        {#each b.making?.files ?? [] as f (f.name)}
          <li class="enter"><Icon name={f.kind === 'video' ? 'film' : f.kind === 'still' ? 'image' : 'sound'} /><span class="file">{f.name}</span>
            <span class="muted num">{f.words === null ? 'Listening' : f.words ? `${f.words} words heard` : 'Nobody speaks'}{f.pictures ? ', seen' : ''}</span></li>
        {/each}
      </ul>
      <button class="btn" onclick={stop}>Stop</button>
      {@render wish()}
    </div>
    <div class="ghosts" aria-hidden="true">{#each [3, 2, 4, 2, 3, 5] as w, i (i)}<span class="skeleton" style:flex={w}></span>{/each}</div>
  </div>
{:else if !b.doc}
  <div class="centre">
    <div class="start enter">
      <h1>{needsModel ? 'Rushes needs its speech model' : 'See your video before it is made'}</h1>
      {#if !needsModel}<p>Rushes watches your footage, picks the parts worth keeping and lays them out as a story you can play. Change anything you like: nothing is rendered, and every change can be undone.</p>{/if}
      {#if trouble}<p class="trouble" role="alert"><Icon name="warn" /><span>{trouble}</span></p>{/if}
      {#if !readOnly}<button class="btn primary" disabled={starting} data-command="board.make" onclick={() => make()}>{b.making?.state === 'failed' ? 'Try again' : 'Make storyboard'}</button>{/if}
      {#if needsModel && !readOnly && app.caps.start}<p class="ways">Or without it:{#if (b.answer?.recordings ?? 1) === 1}<OwnTranscript {take} onused={() => make()} />{/if}<button class="btn sm ghost" disabled={starting} onclick={() => make(true)}>Nobody speaks in it</button></p>{/if}
      {@render wish()}
      {#if !needsModel}<p class="faint">You see a first version early; it gets better for a few minutes. Your footage stays as it is.</p>{/if}
    </div>
  </div>
{:else}
  <div class="board" class:phone={shell.phone}>
    <header class="top">
      <div class="promise">
        <textarea class="title" rows="1" maxlength={TITLE_MOST} aria-label="Title of the video" placeholder={b.busy ? 'The title comes next' : 'Give it a title'} spellcheck="false" bind:value={titleText} onfocus={() => (titleOn = true)} onblur={saveTitle} onkeydown={titleKey}></textarea>
        {#if promise?.titles.length}<p class="others"><span class="muted">Or</span>{#each promise.titles as t (t)}<button class="btn sm" onclick={() => b.edit(`Changed the title to “${t}”`, { title: t })}>{t}</button>{/each}</p>{/if}
        {#if b.doc.point}<p class="point">{b.doc.point}</p>{/if}
        {#if b.doc.made?.languages}
          <BoardLanguage langs={b.doc.made.languages} fonts={b.answer?.caption_fonts} fixed={b.answer?.language_fixed} saved={b.doc.made.style?.['transcribe.language']} {readOnly} busy={starting || b.busy} onread={(choice) => make(false, choice)} />
        {/if}
        {@render wish()}
        <p class="facts num"><span>{kept.length} parts, {clock(b.now!.seconds)}</span>
          {#if missing.length}<button class="btn sm ghost" onclick={() => { const i = missing.findIndex((m) => m.id === selected); select(missing[(i + 1) % missing.length].id); }}><span class="flag"><Icon name="flag" size={14} /></span>{missing.length === 1 ? '1 shot missing' : `${missing.length} shots missing`}</button>{/if}
          {#if ofStyle.length}<button class="btn sm ghost offered" onclick={() => toOffer(ofStyle)}><Icon name="image" size={14} />{ofStyle.length === 1 ? '1 picture of your taste is not in this storyboard' : `${ofStyle.length} pictures of your taste are not in this storyboard`}</button>{/if}
          {#if ofFolder.length}<button class="btn sm ghost offered" onclick={() => toOffer(ofFolder)}><Icon name="plus" size={14} />{ofFolder.length === 1 ? '1 new file in your footage' : `${ofFolder.length} new files in your footage`}</button>{/if}
        </p>
        {#each b.now!.edges ?? [] as e (e.side)}
          <div class="question edge" role="status">
            <Icon name="warn" />
            {#if e.side === 'start'}
              <div>{msg('board.opening')}
                {#if e.near}
                  <button class="btn sm" onclick={() => repairOpening(e)}>{msg(find(e.near.id)?.keep ? 'board.start' : 'board.restore', { line: nearestLine(e.near, b.answer!.words) })}</button>
                {:else if b.steps.undo || b.draft}
                  <button class="btn sm" onclick={() => undo()}>{msg('board.undo')}</button>
                {/if}
              </div>
            {:else}<span>{edgeText(e, b.answer!.words)}</span>{/if}
          </div>
        {/each}
        {#each general as q (q.ask)}<p class="question"><Icon name="question" /><span>{q.ask}</span></p>{/each}
      </div>
      {#if thumb}<figure class="thumb"><img src={thumb.url} style:filter={thumb.filter} alt="Idea for the thumbnail" /><figcaption><b>Thumbnail idea</b> {thumb.idea}</figcaption></figure>{/if}
      <div class="side-top">
        {@render decision()}
        {#if b.busy}{@render progress()}
        {:else if b.newer}<div class="doing"><span>Rushes has a newer version.</span><button class="btn sm" onclick={() => b.edit('Switched to the newer version', { [`storyboard/${profile}`]: { rev: b.answer!.newest } })}>Show it</button></div>
        {:else if b.making?.state === 'failed'}<div class="doing" role="alert"><span>{b.making.error}</span><button class="btn sm" onclick={() => make()}>Try again</button></div>
        {:else if !readOnly && !shell.phone}<button class="btn ghost" data-command="board.make" title="Rushes looks at the footage again. Your changes stay." disabled={starting} onclick={() => make()}><Icon name="rerun" />Make again</button>{/if}
      </div>
    </header>

    <div class="middle"><div class="fit" style:--ratio={ratio}>
      <div class="watch">
        <div class="screen-wrap">
          <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
          <div class="screen" bind:this={screen} onclick={toggle}></div>
        </div>
        <div class="controls">
          <button bind:this={playButton} class="btn play" class:primary={!deciding_} data-command="board.play" aria-label={playing ? 'Pause' : 'Play'} onclick={toggle}><Icon name={playing ? 'pause' : 'play'} />{playing ? 'Pause' : 'Play'}</button>
          <span class="tc num" data-testid="timecode">{clock(time)} <span>/ {clock(b.now!.seconds)}</span></span>
          <p class="last" class:refused={!!b.refused} role="status">{#if b.refused}<span class="trouble">{b.refused}</span>{:else if last}{last.say}{/if}</p>
          <button class="btn icon ghost" data-command="board.undo" aria-label="Undo" title="Undo ({undoKeys})" disabled={!b.steps.undo && !b.draft} onclick={() => undo()}><Icon name="undo" /></button>
          <button class="btn icon ghost" data-command="board.redo" aria-label="Redo" title="Redo ({redoKeys})" disabled={!b.steps.redo} onclick={redo}><Icon name="redo" /></button>
        </div>
      </div>

      <aside class="pane" aria-label="Details">
        <div class="seg" role="tablist" aria-label="Details">
          {#if !shell.phone}<button role="tab" aria-selected={pane === 'part'} onclick={() => (pane = 'part')}>This part</button>
          {:else}<button role="tab" aria-selected={pane === 'part'} onclick={() => (pane = 'part')}>Parts</button>{/if}
          <button role="tab" aria-selected={pane === 'out'} onclick={() => (pane = 'out')}>Left out<span class="num count">{out.length}</span></button>
          <button role="tab" data-command="board.history" aria-selected={pane === 'history'} onclick={() => (pane = 'history')}>History</button>
        </div>
        <div class="pane-body" role="tabpanel">
          {#if pane === 'history'}<BoardHistory {b} onundo={undo} onback={(op) => changed(op, () => b.putBack(op))} />
          {:else if pane === 'out'}{@render leftOut()}
          {:else if shell.phone}
            <ol class="list">
              {#each kept as p (p.id)}
                {@const beat = b.beats.get(p.id)!}
                {@const poster = b.poster(p.id)}
                <li class:on={p.id === part?.id}>
                  <button class="line" data-part={p.id} aria-expanded={p.id === unfolded} onclick={(e) => unfold(p.id, e.currentTarget)}>
                    {#if poster}<img src={poster.src} style:filter={poster.filter} alt="" />{:else}<span class="skeleton"></span>{/if}
                    <span class="what"><b>{nameOf(beat)}</b><small class="muted num">{seconds(p.s)}{#if beat.seen?.kind === 'missing'}<span class="flag"><Icon name="flag" size={12} /> shot missing</span>{/if}</small></span>
                  </button>
                  {#if p.id === unfolded}<div class="open">{@render panel(p.id, false)}</div>{/if}
                </li>
              {/each}
            </ol>
          {:else if part}{@render panel(part.id, true)}{/if}
        </div>
      </aside>
    </div></div>

    {#if !shell.phone}
      <BoardStrip {b} selected={part?.id ?? null} {time} onselect={select} onmove={moveTo} ontrim={trimTo} onseek={(t) => { cued = null; player?.seek(t); }} onout={(ids) => { if (ids.length === 1) { selected = ids[0]; pane = 'part'; } else { selected = ids[0]; pane = 'out'; } }} />
    {/if}
    <p class="honest">{play_?.music ? 'A quick sketch. The full edit mixes the music.' : 'A quick sketch without music.'}{#if approval}{' '}{approved ? 'The full edit follows the parts you approved.' : 'The full edit follows these parts once you approve them.'}{/if} <button class="link" onclick={() => app.go({ view: 'run' })}>Go to the full edit</button>{#if shell.phone && !readOnly && !b.busy}&nbsp;or <button class="link" onclick={() => make()}>make the storyboard again</button>{/if}</p>
  </div>
{/if}
{#if finding && b.now?.parts.some((p) => p.id === finding)}{#key finding}<FindFootage {b} id={finding} onclose={() => (finding = null)} />{/key}{/if}

<style>
  .centre { flex: 1; display: grid; place-items: center; min-height: 0; padding: var(--s-8); }
  .start { display: flex; flex-direction: column; align-items: center; gap: var(--s-6); max-width: 520px; text-align: center; }
  h1 { font-size: var(--fs-3xl); line-height: var(--lh-3xl); font-weight: var(--fw-3xl); letter-spacing: -0.01em; text-wrap: balance; }
  .start p { font-size: var(--fs-lg); line-height: var(--lh-xl); color: var(--c-muted); }
  .start .faint { font-size: var(--fs-sm); color: var(--c-faint); }
  .start .btn { margin: var(--s-2) 0; }
  .ways { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: var(--s-2) var(--s-4); }
  .start .trouble span { text-align: left; }
  .trouble { display: inline-flex; align-items: center; gap: var(--s-3); color: var(--c-warning); }
  .reading { grid-template-rows: 1fr auto; align-items: end; }
  .read { display: flex; flex-direction: column; gap: var(--s-5); width: min(520px, 100%); align-self: center; align-items: flex-start; }
  .read ul { display: flex; flex-direction: column; width: 100%; margin: var(--s-4) 0; padding: 0; list-style: none; }
  .read li { display: flex; align-items: center; gap: var(--s-5); min-height: var(--h-touch); border-top: 1px solid var(--c-line); }
  .read .file { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ghosts { display: flex; gap: var(--s-2); width: 100%; margin-top: var(--s-6); }
  .ghosts span { height: 92px; border-radius: var(--r-md); }

  .board { flex: 1; display: flex; flex-direction: column; gap: var(--s-6); min-height: 0; padding: var(--s-7) var(--s-8) var(--s-5); }
  .top { display: flex; align-items: flex-start; gap: var(--s-8); }
  .promise { flex: 1; display: flex; flex-direction: column; gap: var(--s-2); min-width: 0; }
  .title { width: 100%; margin: calc(-1 * var(--s-2)) calc(-1 * var(--s-4)); padding: var(--s-2) var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; font-size: var(--fs-3xl); line-height: var(--lh-3xl); font-weight: var(--fw-3xl); letter-spacing: -0.01em; resize: none; field-sizing: content; overflow: hidden; transition: background-color var(--m-fast) var(--ease); }
  .title::placeholder { color: var(--c-faint); }
  .title:hover { background: var(--c-surface); }
  .title:focus { background: var(--c-raised); outline: none; }
  .asked { display: flex; align-items: baseline; gap: var(--s-4); max-width: 110ch; text-align: left; }
  .asked > span { flex: none; }
  .asked p { min-width: 0; margin: 0; overflow: hidden; color: var(--c-text); font-size: var(--fs-md); line-height: var(--lh-md); overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
  .asked.whole p { display: block; white-space: pre-wrap; }
  .point { max-width: 110ch; color: var(--c-muted); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-md); }
  .facts { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2); min-height: var(--h-xs); color: var(--c-faint); }
  .others { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); padding-bottom: var(--s-3); }
  .flag { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-warning); }
  .question { display: flex; gap: var(--s-4); color: var(--c-text); }
  .edge button { display: flex; margin-top: var(--s-2); height: auto; min-height: var(--h-md); white-space: normal; text-align: left; overflow-wrap: anywhere; }
  .question :global(svg) { flex: none; margin-top: var(--s-1); color: var(--c-warning); }
  .thumb { display: flex; align-items: center; gap: var(--s-5); max-width: 380px; margin: 0; }
  .thumb img { width: 144px; aspect-ratio: 16 / 9; border-radius: var(--r-sm); object-fit: cover; }
  .thumb figcaption { color: var(--c-muted); }
  .thumb b { display: block; color: var(--c-text); font-weight: 500; }
  .side-top { flex: none; display: flex; flex-direction: column; align-items: flex-end; gap: var(--s-4); }
  .adapted { width: 100%; font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .adapted summary { cursor: pointer; }
  .adapted ul { margin: var(--s-2) 0 0; padding: 0; list-style: none; display: grid; gap: var(--s-2); overflow-wrap: anywhere; }
  .decide { display: flex; flex-direction: column; align-items: flex-end; gap: var(--s-3); max-width: 340px; text-align: right; text-wrap: pretty; }
  .approved { display: flex; align-items: center; gap: var(--s-3); }
  .approved > :global(svg) { color: var(--c-success); }
  .doing { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-sm); color: var(--c-muted); }
  .spin { width: 14px; height: 14px; border: 2px solid var(--c-line-strong); border-top-color: var(--c-text); border-radius: 50%; animation: spin 0.9s linear infinite; }

  .middle { flex: 1; min-height: 0; container-type: size; }
  /* the picture as large as it fits, the words right beside it */
  .fit { display: grid; grid-template-columns: min(100cqw - 340px, (100cqh - 40px) * var(--ratio, 1.78)) minmax(300px, 1fr); gap: var(--s-8); height: 100cqh; }
  .watch { display: flex; flex-direction: column; gap: var(--s-4); min-width: 0; min-height: 0; }
  .screen-wrap { flex: 1; display: grid; place-items: center start; min-height: 0; container-type: size; }
  .screen { width: min(100cqw, 100cqh * var(--ratio, 1.78)); border-radius: var(--r-lg); overflow: hidden; isolation: isolate; background: black; cursor: pointer; } /* isolate: the player's layers stay under every dialog */
  .stand { width: min(100cqw, 100cqh * 1.78); aspect-ratio: 16 / 9; border-radius: var(--r-lg); }
  .controls { display: flex; align-items: center; gap: var(--s-4); }
  .play { min-width: 92px; }
  .tc { white-space: nowrap; }
  .tc span { color: var(--c-faint); }
  .last { flex: 1; min-width: 0; overflow: hidden; color: var(--c-muted); text-align: right; text-overflow: ellipsis; white-space: nowrap; }
  .pane { display: flex; flex-direction: column; gap: var(--s-7); min-width: 0; min-height: 0; }
  .pane .seg { align-self: stretch; }
  .pane .seg button { flex: 1; padding: 0 var(--s-3); }
  .count { color: var(--c-faint); }
  .pane-body { flex: 1; min-height: 0; overflow: auto; }
  .outs, .list { display: flex; flex-direction: column; margin: 0; padding: 0; list-style: none; }
  .outs li { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s-5); padding: var(--s-5) 0; }
  .outs li + li { border-top: 1px solid var(--c-line); }
  .outs small { color: var(--c-muted); }
  .honest { color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .link { padding: 0; border: 0; background: transparent; color: var(--c-muted); text-decoration: underline; text-underline-offset: 2px; cursor: pointer; }
  .link:hover { color: var(--c-text); }

  @media (max-width: 1099px) {
    .board { min-height: auto; padding: var(--s-6); }
    .middle { container-type: normal; }
    .fit { grid-template-columns: minmax(0, 1fr); height: auto; }
    .screen-wrap { flex: none; container-type: inline-size; }
    .screen, .stand { width: min(100cqw, 56dvh * var(--ratio, 1.78)); }
    .top { flex-wrap: wrap; }
  }
  .last.refused { white-space: normal; }
  @media (max-width: 600px) {
    /* no room for the last edit beside the time: History has it. Why an edit was refused gets a line of its own. */
    .last:not(.refused) { opacity: 0; }
    .last.refused { order: 9; flex: 1 0 100%; padding-bottom: var(--s-3); text-align: left; }
    .controls:has(.refused) { flex-wrap: wrap; }
    .controls:has(.refused) .tc { flex: 1; }
    .board { gap: var(--s-5); padding: 0; }
    .top { gap: var(--s-4); }
    .promise { flex-basis: 100%; }
    .point { font-size: var(--fs-md); line-height: var(--lh-md); }
    .facts .btn:not(.offered) { margin: calc(-1 * var(--s-4)) 0; }
    .facts .offered { padding: 0; }
    .side-top:not(:has(*)) { display: none; }
    .side-top { flex: 1; align-items: stretch; }
    .decide { max-width: none; align-items: stretch; text-align: left; }
    .title { min-height: var(--h-touch); margin: 0; padding: var(--s-3) 0; font-size: var(--fs-2xl); line-height: var(--lh-2xl); }
    .fit { gap: var(--s-6); }
    /* the picture stays in view while a part below it is changed */
    .watch { position: sticky; z-index: 5; top: 0; gap: var(--s-2); margin: 0 calc(-1 * var(--s-6)); padding: 0 0 var(--s-3); background: var(--c-bg); }
    .screen { width: min(100cqw, 38dvh * var(--ratio, 1.78)); margin: 0 auto; border-radius: 0; }
    .screen-wrap { place-items: center; }
    .controls { padding: 0 var(--s-6); }
    .list li + li { border-top: 1px solid var(--c-line); }
    .line { scroll-margin-top: calc(min(38dvh, 100vw / var(--ratio)) + 64px); display: flex; align-items: center; gap: var(--s-5); width: 100%; padding: var(--s-4) 0; border: 0; background: transparent; text-align: left; }
    .line img, .line .skeleton { flex: none; width: 104px; height: 58px; border-radius: var(--r-sm); object-fit: cover; }
    .what { display: flex; flex-direction: column; min-width: 0; }
    .what b { font-size: var(--fs-lg); line-height: var(--lh-lg); }
    .what small { display: flex; gap: var(--s-4); }
    .on .line img { outline: 2px solid var(--c-text); outline-offset: -2px; }
    .open { padding: var(--s-4) 0 var(--s-7); }
  }
</style>
