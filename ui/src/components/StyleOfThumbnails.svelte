<script lang="ts">
  // "Use the style of thumbnails": 1 to 12 example pictures are read on the server one by one, the person sees them beside a
  // thumbnail made that way, answers what the examples do not share, and saves it as a new profile or into one of their own.
  import { onDestroy, onMount, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { answersOf, inOrder, sureWord, type LookAnswers } from '../lib/lookModel';
  import { plainError } from '../lib/plainError';
  import { sentence } from '../lib/conversation';
  import { nameProblem, profileSlug } from '../lib/profileStyle';
  import { profileName } from '../lib/home';
  import type { LookRead, LookRow, Take } from '../lib/types';
  import Icon from './Icon.svelte';

  const MOST = 12;
  let { bases, own, taken, onclose, onsaved }: { bases: string[]; own: { id: string; label: string }[]; taken: () => string[]; onclose: () => void; onsaved: (name: string, open: number, locked: string[], shows: boolean) => void } = $props();
  let dialog: HTMLDivElement; let picker = $state<HTMLInputElement>();
  let read = $state<LookRead | null>(null);
  let busy = $state(false); let done = $state(0); let all = $state(0); let problem = $state(''); let dragging = $state(false);
  let examples = $state<{ url: string; name: string }[]>([]); let bad = $state<string[]>([]); let over = $state(''); // more pictures than fit: said until others are chosen
  let answers = $state<LookAnswers>({});
  let picture = $state(''); let drawing = $state(false); let locked = $state<string[]>([]); let shows = $state(true);
  let takes = $state<Take[]>([]); let on = $state('');
  let extend = $state(untrack(() => (bases.includes('talking-head') ? 'talking-head' : bases[0])));
  let into = $state(''); let name = $state(''); let saving = $state(false); let said = $state('');
  let ask: AbortController | null = null;
  onDestroy(() => examples.forEach((x) => URL.revokeObjectURL(x.url)));

  const rows = $derived(read ? inOrder(read.rows) : { asks: [], rest: [] });
  const open = $derived(rows.asks.filter((r) => !(r.id in answers)).length);
  const slug = $derived(profileSlug(name));
  const wrong = $derived(!into && name.trim() ? nameProblem(name, bases) || (taken().includes(slug) ? `You have a profile ${slug} already.` : '') : '');
  const why = (e: unknown, other: string) => { if (!(e instanceof ApiError)) return other; const { text, fix } = plainError(e); return `${sentence(text)} ${sentence(fix)}`.trim(); };

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    dialog.focus();
    app.client.takes().then((t) => { takes = t.filter((x) => !x.hidden && x.videos.length); }).catch(() => undefined);
    return () => { ask?.abort(); requestAnimationFrame(() => opener?.isConnected && opener.focus()); };
  });
  /** Read each picture and add it to the set. One that cannot be read is named and the others stay. */
  async function take(files: File[]) {
    if (!files.length || busy) return;
    const room = MOST - examples.length; const list = files.slice(0, room);
    const mine = new AbortController(); ask = mine;
    busy = true; done = 0; all = list.length; problem = ''; over = files.length > room ? `Rushes reads ${MOST} pictures at most. Only the first ${MOST} were read.` : ''; bad = [];
    let got = read;
    for (const file of list) {
      try {
        const next = await app.client.thumbnailRead(file, got?.id ?? '', mine.signal);
        if (mine.signal.aborted) break;
        got = next; examples = [...examples, { url: URL.createObjectURL(file), name: file.name }];
      } catch (e) { if (mine.signal.aborted) break; bad = [...bad, `${file.name}: ${why(e, 'it could not be read.')}`]; }
      done += 1;
    }
    if (ask === mine) { ask = null; busy = false; }
    if (got && got !== read && !mine.signal.aborted) { read = got; answers = {}; }
    else if (mine.signal.aborted && !read) clear();
  }
  function clear() { examples.forEach((x) => URL.revokeObjectURL(x.url)); examples = []; read = null; answers = {}; picture = ''; bad = []; problem = ''; over = ''; locked = []; shows = true; }
  function stop() { ask?.abort(); ask = null; busy = false; }
  function set(r: LookRow, value: string) { answers = answersOf(answers, r, value); }

  // the still, drawn again a moment after each change
  $effect(() => {
    const got = read; if (!got) return;
    const a = $state.snapshot(answers) as Record<string, string>; const base = into || extend;
    const t = takes.find((x) => x.take === on);
    let dead = false;
    drawing = true;
    const h = setTimeout(() => {
      app.client.lookPicture(got.id, base, a, t ? { take: t.take, file: t.videos[0] } : undefined)
        .then((p) => { if (!dead) { picture = p.picture; problem = ''; locked = p.locked ?? []; shows = p.shows !== false; } }).catch((e: unknown) => { if (!dead) problem = why(e, 'The picture could not be drawn.'); }).finally(() => { if (!dead) drawing = false; });
    }, 200);
    return () => { dead = true; clearTimeout(h); };
  });
  async function save(e: SubmitEvent) {
    e.preventDefault();
    if (!read || saving || (!into && !name.trim()) || wrong) return;
    saving = true; said = '';
    try { const a = $state.snapshot(answers) as Record<string, string>;
      const s = into ? await app.client.thumbnailInto(read.id, into, a) : await app.client.lookSave(read.id, name.trim(), extend, a); onsaved(s.name, s.open.length, s.locked_titles ?? [], s.shows !== false); } catch (err) { said = why(err, 'The style could not be saved.'); } finally { saving = false; }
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
      <label for="ts-{r.id}">{r.title}</label>
      <p>{r.says}</p>
      <small>{sureWord(r)}{#if r.seen}{' · '}{r.seen}{/if}</small>
    </div>
    <div class="pick">
      <select id="ts-{r.id}" class="input" value={own ? 'own' : now} onchange={(e) => set(r, e.currentTarget.value)}>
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
<div class="look dialog" class:wide={!!read} bind:this={dialog} role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="ts-title" onkeydown={keys}>
  <header><h2 id="ts-title">Use the style of thumbnails</h2><button class="btn icon ghost" aria-label="Close" onclick={onclose}><Icon name="x" /></button></header>
  {#if !read || busy}
    <div class="body">
      <p class="about">Choose 1 to {MOST} thumbnails that share a style you like. Rushes measures them on the computer it runs on: where the words stand, their size, letters and colour, what lifts them off the picture, the person, the light and the colours.</p>
      {#if busy}
        <div class="wait" role="status">
          <p>Reading picture {Math.min(done + 1, all)} of {all}</p>
          <div class="line"><i style:width="{Math.max(3, (100 * done) / Math.max(1, all))}%"></i></div>
          <button class="btn" onclick={stop}>Cancel</button>
        </div>
      {:else}
        <div class="drop" class:dragging role="group" aria-label="The examples" ondragover={(e) => { e.preventDefault(); dragging = true; }} ondragleave={() => (dragging = false)} ondrop={(e) => { e.preventDefault(); dragging = false; void take([...(e.dataTransfer?.files ?? [])]); }}>
          <Icon name="image" size={28} /><strong>Drop pictures here</strong><span>or</span>
          <button class="btn primary" onclick={() => picker?.click()}>Choose pictures</button>
          <input bind:this={picker} hidden multiple type="file" aria-label="Picture files" accept="image/jpeg,image/png,image/webp" onchange={(e) => { const f = [...(e.currentTarget.files ?? [])]; e.currentTarget.value = ''; void take(f); }} />
        </div>
      {/if}
      {#each bad as b (b)}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{b}</span></p>{/each}
      {#each [over, problem].filter(Boolean) as p (p)}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{p}</span></p>{/each}
      <p class="note">Only settings are kept. No picture, face, logo or word of the examples goes into your profile. To look for faces Rushes makes a temporary copy, which is deleted at once.</p>
    </div>
  {:else}
    <div class="body two">
      <div class="shown">
        <div class="frame" aria-busy={drawing}>{#if picture}<img src={picture} alt="A thumbnail made in this style" data-testid="thumbs-picture" />{:else}<div class="skeleton blank"></div>{/if}</div>
        <label class="field">Shown on
          <select class="input" bind:value={on}><option value="">The sample</option>{#each takes as t (t.take)}<option value={t.take}>{t.take}</option>{/each}</select>
        </label>
        <div class="ex">
          <span id="ts-ex">Your {examples.length === 1 ? 'example' : `${examples.length} examples`}</span>
          <ul aria-labelledby="ts-ex">{#each examples as x (x.url)}<li><img src={x.url} alt={x.name} /></li>{/each}</ul>
          <button type="button" class="btn" onclick={clear}>Choose others</button>
        </div>
        {#each bad as b (b)}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{b}</span></p>{/each}
        <p class="sum" data-testid="thumbs-summary">{read.summary}</p>
        {#if locked.length}<p class="sum" data-testid="thumbs-locked">You locked these in this profile, so they stay as they are: {locked.join(', ')}.</p>{/if}
        {#if !shows}<p class="bad" role="status"><Icon name="warn" size={14} /><span>{locked.length ? 'This profile makes another kind of thumbnail, and what is locked keeps it so: this style will not show.' : 'Nothing is chosen yet, so this profile keeps its own kind of thumbnail.'}</span></p>{/if}
        {#each [over, problem].filter(Boolean) as p (p)}<p class="bad" role="alert"><Icon name="warn" size={14} /><span>{p}</span></p>{/each}
      </div>
      <div class="found">
        {#if rows.asks.length}
          <h3 id="ts-asks">Your examples differ here, or Rushes is not sure. What do you want?</h3>
          <ul aria-labelledby="ts-asks">{#each rows.asks as r (r.id)}{@render row(r)}{/each}</ul>
        {/if}
        <h3 id="ts-read">What it read</h3>
        <ul aria-labelledby="ts-read">{#each rows.rest as r (r.id)}{@render row(r)}{/each}</ul>
        {#if read.cannot.length}
          <h3 id="ts-cannot">Not possible yet</h3>
          <ul class="plain" aria-labelledby="ts-cannot">{#each read.cannot as c (c.what)}<li>{c.what}<small>{c.instead}</small></li>{/each}</ul>
        {/if}
        <details><summary>What Rushes did not look at</summary><ul class="plain">{#each read.not_read as x (x)}<li>{x}</li>{/each}</ul></details>
      </div>
    </div>
    <form onsubmit={save} novalidate>
      {#if own.length}<label class="field">Save in<select class="input" bind:value={into}><option value="">A new profile</option>{#each own as o (o.id)}<option value={o.id}>{o.label}</option>{/each}</select></label>{/if}
      {#if !into}<label class="field">Name<input class="input" bind:value={name} type="text" autocomplete="off" spellcheck="false" maxlength="80" placeholder="My look" aria-invalid={!!wrong} aria-describedby="ts-said" /></label>
      <label class="field">Built on<select class="input" bind:value={extend}>{#each bases as b (b)}<option value={b}>{profileName(b)}</option>{/each}</select></label>{/if}
      <p id="ts-said" class="said" class:bad={!!wrong || !!said} role="status">{wrong || said || (open ? `${open} open question${open === 1 ? '' : 's'}: left as they are if you save now.` : '')}</p>
      <button type="submit" class="btn primary" disabled={(!into && !name.trim()) || !!wrong || saving}>{saving ? 'Saving…' : into ? 'Save in profile' : 'Save as profile'}</button>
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
  .wait p { font-variant-numeric: tabular-nums; }
  .wait { display: grid; gap: var(--s-4); justify-items: start; margin-top: var(--s-6); }
  .line { width: 100%; height: 2px; background: var(--c-line); }
  .line i { display: block; height: 100%; background: var(--c-text); transition: width var(--m-fast) linear; }
  .bad { display: flex; align-items: start; gap: var(--s-3); margin-top: var(--s-4); color: var(--c-danger); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .two { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--s-7); overflow: hidden; }
  .shown { display: flex; flex-direction: column; gap: var(--s-4); min-height: 0; overflow: auto; }
  .frame { flex: none; display: grid; place-items: center; }
  .frame img { max-width: 100%; max-height: 52dvh; border-radius: var(--r-sm); }
  .blank { width: 100%; aspect-ratio: 16 / 9; border-radius: var(--r-sm); }
  .ex { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  .ex ul { grid-column: 1 / -1; grid-row: 2; display: grid; grid-template-columns: repeat(auto-fill, minmax(104px, 1fr)); gap: var(--s-2); }
  .ex img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--r-sm); outline: 1px solid var(--c-line); outline-offset: -1px; }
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
    .pick select, .field .input, form .btn, .ex .btn { min-height: var(--h-touch); }
    input[type='color'] { width: var(--h-touch); height: var(--h-touch); }
    form .field { flex: 1 1 40%; }
    form .field .input { width: 100%; }
    form .btn { width: 100%; }
    .said { flex-basis: 100%; }
    .said:empty { display: none; }
  }
</style>
