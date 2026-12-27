<script lang="ts">
  // Find free footage for one part (#1100): search, look, choose the seconds, put it in. Nothing is asked of the
  // internet before Search is pressed. Switching kinds repeats the last search.
  import { onMount } from 'svelte';
  import Icon from './Icon.svelte';
  import type { BoardSession } from '../lib/boardSession.svelte';
  import { factsOf, holdOf, leftOut, listed, seenOf, underWay, type Brought, type Coming, type FootageKind, type FootagePanel, type FoundItem, type FoundList } from '../lib/footage';
  import { fmtBytes } from '../lib/home';
  import { focusTrap } from '../lib/focusTrap';
  import { clock, nameOf, seconds } from '../lib/storyboard';

  let { b, id, onclose }: { b: BoardSession; id: string; onclose: () => void } = $props();
  const beat = $derived(b.beats.get(id)!);
  const length = $derived(b.now?.parts.find((p) => p.id === id)?.s ?? 5);
  let panel = $state.raw<FootagePanel | null>(null);
  let words = $state('');
  let submitted = '';
  let request = 0;
  let kind = $state<FootageKind>('video');
  let found = $state.raw<FoundList | null>(null);
  let searching = $state(false);
  let trouble = $state('');
  let playing = $state<string | null>(null);
  let taking = $state.raw<FoundItem | null>(null);
  let coming = $state.raw<Coming | null>(null);
  let brought = $state.raw<Brought | null>(null);
  let from = $state(0);
  let input = $state<HTMLInputElement>();
  let video = $state<HTMLVideoElement>();
  let gone = false;
  const names = $derived((panel?.asked ?? []).filter((a) => a.kinds.includes(kind)).map((a) => a.name));
  const hold = $derived(brought ? holdOf(length, from, brought.kind === 'clip' ? brought.seconds : null) : 0);
  const last = $derived(Math.max(0, (brought?.seconds ?? 0) - 0.5));
  const said = (e: unknown) => (e instanceof Error ? e.message : 'Rushes is not reachable.');

  onMount(() => {
    void b.client.footage(b.take, b.profile, id).then((got) => {
      if (gone) return;
      panel = got;
      words ||= got.words;
      if (!got.private) requestAnimationFrame(() => { input?.focus(); input?.select(); });
    }, (e) => (trouble = said(e)));
    return () => { gone = true; };
  });

  function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!panel || panel.private || taking || !words.trim()) return;
    submitted = words;
    void search();
  }
  async function search() {
    const turn = ++request;
    [searching, trouble, playing, found] = [true, '', null, null];
    try {
      const got = await b.client.footageFind(b.take, b.profile, submitted, kind);
      if (gone || turn !== request) return;
      submitted = got.words;
      found = got;
    } catch (x) {
      if (gone || turn !== request) return;
      trouble = said(x);
    }
    searching = false;
  }
  function choose(k: FootageKind) {
    if (k === kind) return;
    kind = k;
    if (submitted) void search();
  }
  async function allow(on: boolean) {
    ++request;
    back();
    [submitted, searching, found, trouble] = ['', false, null, ''];
    try {
      const got = await b.client.setPrivate(b.take, b.profile, !on);
      panel = panel && { ...panel, private: got.private };
    } catch (x) { trouble = said(x); }
  }
  async function take(f: FoundItem) {
    [taking, coming, trouble, playing] = [f, null, '', null];
    try {
      coming = (await b.client.footageGet(b.take, b.profile, id, f.id, found?.words ?? '')).coming;
      while (!gone && taking === f && underWay(coming)) {
        await new Promise((done) => setTimeout(done, 600));
        coming = (await b.client.footage(b.take, b.profile, '')).coming;
      }
      if (gone || taking !== f) return;
      if (coming?.state === 'done' && coming.file && coming.id === f.id) { brought = coming.file; from = brought.stretches[0]?.from ?? 0; return; }
      trouble = coming?.state === 'failed' ? coming.error : '';
    } catch (x) { trouble = said(x); }
    taking = null;
  }
  /** Ask for it. The results come back once the server says that it is over and nothing is left. */
  async function stop() { try { coming = (await b.client.footageStop(b.take, b.profile)).coming; } catch (x) { trouble = said(x); taking = null; } }
  function back() { [brought, taking] = [null, null]; }
  function put() {
    if (!brought) return;
    b.edit(`“${nameOf(beat)}” shows “${brought.source.title.slice(0, 80)}”`, { [`beats/${id}/seen`]: { seen: seenOf(brought, from, length) } });
    onclose();
  }
  /** The chosen seconds, over and over. */
  function loop() { if (video && (video.currentTime < from - 0.3 || video.currentTime > from + hold)) video.currentTime = from; }
  $effect(() => { const at = from; if (video && Math.abs(video.currentTime - at) > 0.05) video.currentTime = at; });
</script>

<div class="backdrop" role="presentation" onmousedown={(e) => e.currentTarget === e.target && onclose()}>
  <div class="find panel" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="find-title" use:focusTrap={onclose}>
    <header>
      <div><h2 id="find-title">Find footage</h2><p class="muted">For “{nameOf(beat)}”, {seconds(length)}</p></div>
      <button class="btn icon ghost" aria-label="Close" onclick={onclose}><Icon name="x" /></button>
    </header>

    {#if panel?.private}
      <div class="state"><Icon name="lock" size={20} /><p>This project is private. Rushes asks nobody on the internet for it, in any style.</p><button class="btn" onclick={() => allow(true)}>Allow it for this project</button></div>
    {:else if brought}
      <div class="stretch">
        <div class="view">
          {#if brought.kind === 'clip' && taking?.preview}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video bind:this={video} src={b.client.footageLook(b.take, b.profile, brought.id, 'preview.mp4')} muted autoplay loop playsinline
              ontimeupdate={loop} onloadedmetadata={() => { if (video) video.currentTime = from; }}
              onerror={() => (trouble = 'The preview could not play. The checked clip is in your project.')}></video>
          {:else}<img src={b.client.footageLook(b.take, b.profile, brought.id, 'picture.jpg')} alt={brought.source.title} />{/if}
        </div>
        <div class="choose">
          <h3>{brought.source.title}</h3>
          {#if brought.kind === 'clip'}
            {#if brought.stretches.length && last > 0}
              <div class="best" role="radiogroup" aria-label="Which seconds">
                {#each brought.stretches as s, n (s.from)}
                  <button class="btn" role="radio" aria-checked={Math.abs(from - s.from) < 0.01} class:on={Math.abs(from - s.from) < 0.01} onclick={() => (from = s.from)}><b class="num">{clock(s.from)}</b><span class="muted">{n ? s.why[0].toUpperCase() + s.why.slice(1) : `Best: ${s.why}`}</span></button>
                {/each}
              </div>
            {/if}
            {#if last > 0}
              <label class="from"><span>Starts at <b class="num">{from.toFixed(1)} s</b>, shows {seconds(hold)}</span><input type="range" min="0" max={last} step="0.1" bind:value={from} /></label>
            {/if}
            {#if hold < length - 0.05}<p class="muted">The recording returns when the clip ends.</p>{/if}
          {/if}
          {#if brought.source.credit}<p class="muted">Rushes puts this into the description: {brought.source.credit}</p>{/if}
          {#if taking?.people}<p class="note"><Icon name="person" size={14} /><span>People may be recognised here. Ask them before you advertise with it.</span></p>{/if}
          <div class="actions"><button class="btn" onclick={back}>Back</button><button class="btn primary" onclick={put}>Put it in</button></div>
        </div>
      </div>
    {:else}
      <form onsubmit={submit}>
        <input class="input" bind:this={input} bind:value={words} maxlength="80" aria-label="Search words" placeholder="What should be seen?" spellcheck="false" />
        <div class="seg" role="group" aria-label="Kind">{#each [['video', 'Videos'], ['photo', 'Photos']] as const as [k, label] (k)}<button type="button" disabled={!!taking} aria-pressed={kind === k} onclick={() => choose(k)}>{label}</button>{/each}</div>
        <button class="btn primary" type="submit" disabled={!!taking || searching || !words.trim() || !panel}><Icon name="search" />{searching ? 'Searching' : 'Search'}</button>
      </form>
      {#if panel}<p class="sent muted">Only these words are sent, to {listed(names)}. Switching between Photos and Videos repeats your last search. <button class="link" onclick={() => allow(false)}>Never for this project</button></p>{/if}

      <div class="results" aria-live="polite" aria-busy={searching}>
        {#if trouble}<p class="trouble" role="alert"><Icon name="warn" size={14} />{trouble}</p>{/if}
        {#if taking}
          <div class="state">
            <p>{coming?.state === 'stopping' ? `Stopping “${taking.title}”` : coming?.got ? `Getting “${taking.title}”` : `Asking for “${taking.title}”`}</p>
            <progress max={coming?.total || 1} value={coming?.total ? coming.got : undefined}></progress>
            <p class="muted num">{#if coming?.total && coming.got >= coming.total}Checking the file{:else if coming?.got}{fmtBytes(coming.got)}{coming.total ? ` of ${fmtBytes(coming.total)}` : ''}{:else}&nbsp;{/if}</p>
            <button class="btn" disabled={coming?.state === 'stopping'} onclick={stop}>Stop</button>
          </div>
        {:else if searching}
          <ul>{#each { length: 6 } as _, n (n)}<li><div class="pic skeleton"></div></li>{/each}</ul>
        {:else if found}
          {#each found.problems as p (p)}<p class="trouble"><Icon name="warn" size={14} />{p}</p>{/each}
          {#if found.results.length}
            <ul>
              {#each found.results as f (f.id)}
                <li>
                  <div class="pic">
                    {#if playing === f.id}
                      <!-- svelte-ignore a11y_media_has_caption -->
                      <video src={b.client.footageLook(b.take, b.profile, f.id, 'preview.mp4')} poster={f.picture ? b.client.footageLook(b.take, b.profile, f.id, 'picture.jpg') : undefined} controls muted autoplay playsinline onerror={() => { playing = null; trouble = 'There is no preview of this one. Look at it on its own page.'; }}></video>
                    {:else}
                      {#if f.picture}<img src={b.client.footageLook(b.take, b.profile, f.id, 'picture.jpg')} alt="" loading="lazy" onerror={(e) => ((e.currentTarget as HTMLElement).style.visibility = 'hidden')} />{/if}
                      {#if f.preview}<button class="play" aria-label="Play {f.title}" onclick={() => (playing = f.id)}><Icon name="play" size={20} /></button>{/if}
                    {/if}
                  </div>
                  <p class="name" title={f.title}>{f.title}</p>
                  <p class="muted num">{factsOf(f)}</p>
                  <p class="muted maker" title={f.maker}>{f.maker}</p>
                  <div class="foot">
                    <p class="muted">{#if f.terms.url}<a href={f.terms.url} target="_blank" rel="noopener noreferrer">{f.terms.label}</a>{:else}{f.terms.label}{/if}, <a href={f.page} target="_blank" rel="noopener noreferrer">{f.library}</a></p>
                    <button class="btn sm" aria-label="Use {f.title}" onclick={() => take(f)}>Use</button>
                  </div>
                </li>
              {/each}
            </ul>
          {:else}<div class="state"><p>Nothing found for “{found.words}”.</p><p class="muted">Try one plain word for what should be seen.</p></div>{/if}
          {#if leftOut(found)}<p class="muted">{leftOut(found)}</p>{/if}
        {/if}
      </div>
    {/if}
    {#if (brought || panel?.private) && trouble}<p class="trouble" role="alert"><Icon name="warn" size={14} />{trouble}</p>{/if}
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; display: grid; place-items: center; padding: var(--s-6); background: color-mix(in srgb, var(--c-bg) 78%, transparent); }
  .find { display: flex; flex-direction: column; gap: var(--s-6); width: min(1120px, 100%); max-height: min(860px, 100%); padding: var(--s-8); box-shadow: var(--e-dialog); outline: none; }
  header { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s-6); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); }
  h3 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-md); overflow-wrap: anywhere; }
  form { display: flex; align-items: center; gap: var(--s-4); }
  form .input { flex: 1; min-width: 0; }
  .sent { margin-top: calc(-1 * var(--s-3)); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .link { padding: 0; border: 0; background: transparent; color: var(--c-muted); font: inherit; text-decoration: underline; text-underline-offset: 2px; cursor: pointer; }
  .link:hover { color: var(--c-text); }
  .results { display: flex; flex-direction: column; gap: var(--s-5); flex: 1; min-height: 200px; overflow: auto; }
  ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: var(--s-7) var(--s-6); margin: 0; padding: 0; list-style: none; }
  li { display: flex; flex-direction: column; gap: var(--s-1); min-width: 0; font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .pic { position: relative; aspect-ratio: 16 / 9; margin-bottom: var(--s-2); border-radius: var(--r-sm); overflow: hidden; background: var(--c-raised); }
  .pic img, .pic video { width: 100%; height: 100%; object-fit: cover; }
  .pic video { object-fit: contain; background: black; }
  .play { position: absolute; inset: 0; display: grid; place-items: center; width: 100%; border: 0; background: transparent; color: var(--c-on-media); cursor: pointer; }
  .play :global(svg) { box-sizing: content-box; padding: var(--s-4); border-radius: 50%; background: var(--c-media-scrim); }
  .play:focus-visible { outline-offset: -2px; }
  .name, .maker { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .name { font-size: var(--fs-md); line-height: var(--lh-md); font-weight: var(--fw-md); }
  .foot { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); margin-top: auto; }
  a { color: inherit; text-underline-offset: 2px; }
  .state { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--s-4); min-height: 200px; text-align: center; text-wrap: balance; }
  progress { width: min(320px, 100%); accent-color: var(--c-text); }
  .trouble, .note { display: flex; align-items: flex-start; gap: var(--s-3); }
  .trouble :global(svg), .note :global(svg) { flex: none; margin-top: var(--s-1); color: var(--c-warning); }
  .stretch { display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(260px, 1fr); gap: var(--s-8); min-height: 0; overflow: auto; }
  .view { align-self: start; aspect-ratio: 16 / 9; border-radius: var(--r-md); overflow: hidden; background: black; }
  .view video, .view img { width: 100%; height: 100%; object-fit: contain; }
  .choose { display: flex; flex-direction: column; gap: var(--s-6); min-width: 0; }
  .choose p { overflow-wrap: anywhere; font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .best { display: flex; flex-direction: column; gap: var(--s-2); }
  .best .btn { justify-content: flex-start; gap: var(--s-4); }
  .best .on { background: var(--c-hover); box-shadow: inset 0 0 0 1px var(--c-text); }
  .from { display: flex; flex-direction: column; gap: var(--s-3); }
  .from input { width: 100%; accent-color: var(--c-text); }
  .actions { display: flex; justify-content: flex-end; gap: var(--s-4); margin-top: auto; }
  @media (max-width: 700px) {
    .backdrop { padding: 0; }
    .find { width: 100%; height: 100%; max-height: none; padding: var(--s-6); border: 0; border-radius: 0; }
    form { flex-wrap: wrap; }
    form .input { flex: 1 0 100%; }
    form .btn { flex: 1; }
    .link { min-height: var(--h-touch); }
    ul { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--s-6) var(--s-5); }
    li { height: 100%; }
    .foot { flex: 1; flex-direction: column; align-items: stretch; margin-top: 0; }
    .foot .btn { margin-top: auto; }
    .stretch { grid-template-columns: minmax(0, 1fr); gap: var(--s-6); }
    .actions .btn { flex: 1; }
  }
</style>
