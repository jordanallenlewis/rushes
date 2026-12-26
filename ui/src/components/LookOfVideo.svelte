<script lang="ts">
  // "Use the look of a video" (#1049): one finished video is read on the server, the person looks through what was found
  // on a still of their own recording, answers what could not be read well, and saves a new profile.
  import { onMount, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { answersOf, inOrder, sureWord, type LookAnswers } from '../lib/lookModel';
  import { plainError } from '../lib/plainError';
  import { sentence } from '../lib/conversation';
  import { nameProblem, profileSlug } from '../lib/profileStyle';
  import { profileName } from '../lib/home';
  import { fmtTime } from '../lib/runModel';
  import type { LookRead, LookRow, Take } from '../lib/types';
  import Icon from './Icon.svelte';

  let { bases, taken, onclose, onsaved }: { bases: string[]; taken: () => string[]; onclose: () => void; onsaved: (name: string, open: number) => void } = $props();
  let dialog: HTMLDivElement; let picker = $state<HTMLInputElement>();
  let read = $state<LookRead | null>(null);
  let busy = $state(false); let sent = $state(0); let problem = $state(''); let dragging = $state(false);
  let answers = $state<LookAnswers>({});
  let picture = $state(''); let drawing = $state(false);
  let takes = $state<Take[]>([]); let on = $state('');
  let extend = $state(untrack(() => (bases.includes('talking-head') ? 'talking-head' : bases[0])));
  let name = $state(''); let saving = $state(false); let said = $state('');
  let ask: AbortController | null = null;

  const rows = $derived(read ? inOrder(read.rows) : { asks: [], rest: [] });
  const open = $derived(rows.asks.filter((r) => !(r.id in answers)).length);
  const slug = $derived(profileSlug(name));
  const wrong = $derived(name.trim() ? nameProblem(name, bases) || (taken().includes(slug) ? `You have a profile ${slug} already.` : '') : '');
  const why = (e: unknown, other: string) => { if (!(e instanceof ApiError)) return other; const { text, fix } = plainError(e); return `${sentence(text)} ${sentence(fix)}`.trim(); };

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    dialog.focus();
    app.client.takes().then((t) => { takes = t.filter((x) => !x.hidden && x.videos.length); }).catch(() => undefined);
    return () => { ask?.abort(); requestAnimationFrame(() => opener?.isConnected && opener.focus()); };
  });
  async function take(file: File | undefined) {
    if (!file || busy) return;
    const mine = new AbortController(); ask = mine;
    busy = true; problem = ''; sent = 0;
    try {
      const got = await app.client.lookRead(file, (n, all) => (sent = all ? n / all : 1), mine.signal);
      if (!mine.signal.aborted) { answers = {}; read = got; }
    } catch (e) { if (!mine.signal.aborted) problem = why(e, 'The video could not be read.'); } finally { if (ask === mine) { ask = null; busy = false; } }
  }
  function stop() { ask?.abort(); ask = null; busy = false; }
  function set(r: LookRow, value: string) { answers = answersOf(answers, r, value); }

  // the still, drawn again a moment after each change
  $effect(() => {
    const got = read; if (!got) return;
    const a = $state.snapshot(answers) as Record<string, string>; const base = extend;
    const t = takes.find((x) => x.take === on);
    let dead = false;
    drawing = true;
    const h = setTimeout(() => {
      app.client.lookPicture(got.id, base, a, t ? { take: t.take, file: t.videos[0] } : undefined)
        .then((p) => { if (!dead) { picture = p.picture; problem = ''; } }).catch((e: unknown) => { if (!dead) problem = why(e, 'The picture could not be drawn.'); }).finally(() => { if (!dead) drawing = false; });
    }, 200);
    return () => { dead = true; clearTimeout(h); };
  });
  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (!read || saving || !name.trim() || wrong) return;
    saving = true; said = '';
    try { const s = await app.client.lookSave(read.id, name.trim(), extend, $state.snapshot(answers) as Record<string, string>); onsaved(s.name, s.open.length); } catch (err) { said = why(err, 'The profile could not be saved.'); } finally { saving = false; }
  }
  function keys(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onclose(); return; }
    if (e.key === 'Tab') {
      const items = [...dialog.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]):not([hidden]), select:not([disabled]), summary')].filter((x) => x.offsetParent !== null);
      const at = items.indexOf(document.activeElement as HTMLElement);
      if (e.shiftKey ? at <= 0 : at === items.length - 1) { e.preventDefault(); items[e.shiftKey ? items.length - 1 : 0]?.focus(); }
      return;
    }
    if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
  }
</script>

{#snippet row(r: LookRow)}
  {@const now = answers[r.id] ?? r.pick ?? ''}
  {@const own = now.startsWith('#')}
  <li data-look={r.id} class:ask={r.ask && !(r.id in answers)}>
    <div class="what">
      <label for="lk-{r.id}">{r.title}</label>
      <p>{r.says}</p>
      <small>{sureWord(r)}{#if r.at.length}{' · '}seen at {fmtTime(r.at[0])}{/if}{#if r.seen}{' · '}{r.seen}{/if}</small>
    </div>
    <div class="pick">
      <select id="lk-{r.id}" class="input" value={own ? 'own' : now} onchange={(e) => set(r, e.currentTarget.value)}>
        {#if r.ask && !(r.id in answers)}<option value="" disabled>Please choose</option>{/if}
        {#each r.choices as c (c.id)}<option value={c.id}>{c.label}{r.ask && c.id === r.guess ? ' (looks like this)' : ''}</option>{/each}
        {#if own}<option value="own">{now}</option>{/if}
        {#if !r.choices.some((c) => c.id === 'leave')}<option value="leave">Leave as it is</option>{/if}
      </select>
      {#if r.custom}<input type="color" aria-label="{r.title}: another colour" value={own ? now : (r.colour ?? r.choices[0].label)} onchange={(e) => set(r, e.currentTarget.value)} />{/if}
    </div>
  </li>
{/snippet}

<div class="smoke scrim" role="presentation" onclick={onclose}></div>
<div class="look dialog" class:wide={!!read} bind:this={dialog} role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="lk-title" onkeydown={keys}>
  <header><h2 id="lk-title">Use the look of a video</h2><button class="btn icon ghost" aria-label="Close" onclick={onclose}><Icon name="x" /></button></header>
  {#if !read}
    <div class="body">
      <p class="about">Choose one finished video whose look you like. Rushes reads it on the computer it runs on: letters, colours, where words stand, how they come in, how the picture moves and changes, and sound.</p>
      {#if busy}
        <div class="wait" role="status">
          <p>{sent < 1 ? `Copying the video, ${Math.round(100 * sent)} %` : 'Reading the look. This can take a minute.'}</p>
          <div class="line" class:still={sent >= 1}><i style:width="{Math.max(3, 100 * sent)}%"></i></div>
          <button class="btn" onclick={stop}>Cancel</button>
        </div>
      {:else}
        <div class="drop" class:dragging role="group" aria-label="The video" ondragover={(e) => { e.preventDefault(); dragging = true; }} ondragleave={() => (dragging = false)} ondrop={(e) => { e.preventDefault(); dragging = false; void take(e.dataTransfer?.files[0]); }}>
          <Icon name="film" size={28} /><strong>Drop a video here</strong><span>or</span>
          <button class="btn primary" onclick={() => picker?.click()}>Choose a video</button>
          <input bind:this={picker} hidden type="file" aria-label="Video file" accept="video/*,.mkv,.mts" onchange={(e) => { void take(e.currentTarget.files?.[0]); e.currentTarget.value = ''; }} />
        </div>
      {/if}
      {#if problem}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{problem}</span></p>{/if}
      <p class="note">Only settings are kept. No picture, music, logo, font or text of the video goes into your profile, and the copy is deleted once it is read.</p>
    </div>
  {:else}
    <div class="body two">
      <div class="shown">
        <div class="frame" aria-busy={drawing}>{#if picture}<img src={picture} alt="A still with the words as chosen" data-testid="look-picture" />{:else}<div class="skeleton blank"></div>{/if}</div>
        <label class="field">Shown on
          <select class="input" bind:value={on}><option value="">The sample</option>{#each takes as t (t.take)}<option value={t.take}>{t.take}</option>{/each}</select>
        </label>
        <p class="sum" data-testid="look-summary">{read.summary}</p>
        {#if problem}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{problem}</span></p>{/if}
      </div>
      <div class="found">
        {#if rows.asks.length}
          <h3 id="lk-asks">Rushes is not sure. What do you see?</h3>
          <ul aria-labelledby="lk-asks">{#each rows.asks as r (r.id)}{@render row(r)}{/each}</ul>
        {/if}
        <h3 id="lk-read">What it read</h3>
        <ul aria-labelledby="lk-read">{#each rows.rest as r (r.id)}{@render row(r)}{/each}</ul>
        {#if read.cannot.length}
          <h3 id="lk-cannot">Not possible yet</h3>
          <ul class="plain" aria-labelledby="lk-cannot">{#each read.cannot as c (c.what)}<li>{c.what}<small>{c.instead}</small></li>{/each}</ul>
        {/if}
        <details><summary>What Rushes did not look at</summary><ul class="plain">{#each read.not_read as x (x)}<li>{x}</li>{/each}</ul></details>
      </div>
    </div>
    <form onsubmit={save} novalidate>
      <label class="field">Name<input class="input" bind:value={name} type="text" autocomplete="off" spellcheck="false" maxlength="80" placeholder="My look" aria-invalid={!!wrong} aria-describedby="lk-said" /></label>
      <label class="field">Built on<select class="input" bind:value={extend}>{#each bases as b (b)}<option value={b}>{profileName(b)}</option>{/each}</select></label>
      <p id="lk-said" class="said" class:bad={!!wrong || !!said} role="status">{wrong || said || (open ? `${open} open question${open === 1 ? '' : 's'}: left as they are if you save now.` : '')}</p>
      <button type="submit" class="btn primary" disabled={!name.trim() || !!wrong || saving}>{saving ? 'Saving…' : 'Save as profile'}</button>
    </form>
  {/if}
</div>

<style>
  .scrim { z-index: 60; }
  .look { position: fixed; z-index: 61; top: 50%; left: 50%; translate: -50% -50%; display: flex; flex-direction: column; width: min(560px, calc(100vw - var(--s-8))); max-height: calc(100dvh - var(--s-8)); padding: 0; overflow: hidden; }
  .look:focus { outline: none; }
  .wide { width: min(1200px, calc(100vw - var(--s-8))); }
  header { flex: none; display: flex; align-items: center; justify-content: space-between; padding: var(--s-5) var(--s-5) var(--s-4) var(--s-7); }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  h3 { margin: var(--s-6) 0 var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); font-weight: 550; }
  .found h3:first-child { margin-top: 0; }
  .body { flex: 1; min-height: 0; overflow: auto; padding: 0 var(--s-7) var(--s-7); }
  .about, .note, small, .sum { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .note { margin-top: var(--s-5); }
  .drop { display: flex; flex-direction: column; align-items: center; gap: var(--s-3); margin-top: var(--s-6); padding: var(--s-8) var(--s-6); border: 1px dashed var(--c-line-strong); border-radius: var(--r-md); color: var(--c-muted); }
  .drop strong { color: var(--c-text); }
  .dragging { background: var(--c-hover); }
  .wait { display: grid; gap: var(--s-4); justify-items: start; margin-top: var(--s-6); }
  .line { width: 100%; height: 2px; background: var(--c-line); }
  .line i { display: block; height: 100%; background: var(--c-text); transition: width var(--m-fast) linear; }
  .line.still i { opacity: 0.5; }
  .bad { display: flex; align-items: start; gap: var(--s-3); margin-top: var(--s-4); color: var(--c-danger); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .two { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--s-7); overflow: hidden; }
  .shown { display: flex; flex-direction: column; gap: var(--s-4); min-height: 0; overflow: auto; }
  .frame { flex: none; display: grid; place-items: center; }
  .frame img { max-width: 100%; max-height: 52dvh; border-radius: var(--r-sm); }
  .blank { width: 100%; aspect-ratio: 16 / 9; border-radius: var(--r-sm); }
  .found { min-height: 0; overflow: auto; }
  ul { list-style: none; margin: 0; padding: 0; }
  .found > ul:not(.plain) > li { display: flex; align-items: start; gap: var(--s-5); padding: var(--s-4) 0; border-top: 1px solid var(--c-line); }
  .found .ask .what p { color: var(--c-warning); }
  .what { flex: 1; min-width: 0; }
  .what label { font-weight: 550; }
  .what p, .what small { overflow-wrap: anywhere; }
  .pick { flex: none; display: flex; gap: var(--s-2); width: 248px; }
  .pick select { flex: 1; min-width: 0; }
  input[type='color'] { flex: none; width: var(--h-md, 32px); height: var(--h-md, 32px); padding: 2px; border: 1px solid var(--c-line-strong); border-radius: var(--r-sm); background: none; }
  .plain li { padding: var(--s-2) 0; }
  .plain small { display: block; }
  details { margin-top: var(--s-6); }
  summary { color: var(--c-muted); font-size: var(--fs-sm); cursor: pointer; }
  .field { display: grid; gap: var(--s-2); color: var(--c-muted); font-size: var(--fs-sm); }
  form { flex: none; display: flex; flex-wrap: wrap; align-items: end; gap: var(--s-4); padding: var(--s-4) var(--s-7) var(--s-5); border-top: 1px solid var(--c-line); }
  form .field .input { width: 200px; }
  .said { flex: 1; min-width: 160px; margin: 0; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .said.bad { color: var(--c-danger); }
  @media (max-width: 719px) {
    .look, .wide { inset: 0; translate: none; width: 100%; max-height: none; border-radius: 0; }
    .two { display: block; overflow: auto; }
    .shown, .found { overflow: visible; }
    .frame img { max-height: 34dvh; }
    .found { margin-top: var(--s-6); }
    .found > ul:not(.plain) > li { flex-direction: column; gap: var(--s-3); }
    .pick { width: 100%; }
    .pick select, .field .input, form .btn { min-height: var(--h-touch); }
    input[type='color'] { width: var(--h-touch); height: var(--h-touch); }
    form .field { flex: 1 1 40%; }
    form .field .input { width: 100%; }
    form .btn { width: 100%; }
    .said { flex-basis: 100%; }
    .said:empty { display: none; }
  }
</style>
