<script lang="ts">
  import { onDestroy, untrack } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { steps, type FirstSetup, type Step, type SetupMovie } from '../../lib/firstSetup';
  import { downloads } from '../../lib/setupDownloads.svelte';
  import { refusedFile } from '../../lib/uploads.svelte';
  import { emptyProject, projectFromFiles } from '../../lib/dropped';
  import ExampleDownload from '../start/ExampleDownload.svelte';
  import Icon from '../Icon.svelte';

  let { journal, features, repair, leave, blocked, own, waitingFiles }: {
    journal: FirstSetup; features: string[]; repair: (step: Step) => void; leave: (show: () => void) => Promise<void>;
    blocked: boolean; own: boolean; waitingFiles: File[];
  } = $props();
  let movie = $state.raw<SetupMovie>();
  let problem = $state('');
  let running = $state(false);
  let seen = $state(false);
  let beforeCut = false;
  let over = $state(false);
  let example = $state<ReturnType<typeof ExampleDownload>>();
  let picker = $state<HTMLInputElement>();
  let opening = $state(false);
  let gone = false;
  const waiting = $derived(downloads.active && !downloads.paused);
  const requested = $derived(journal.choices?.speech?.state === 'saved');
  const deferred = $derived(steps.slice(0, -1).filter(s => journal.choices?.[s.id]?.state !== 'saved'));
  const unresolved = $derived(movie?.rows.filter(r => r.state !== 'ok') ?? []);
  const missing = $derived(downloads.rows.blocked);
  const transcript = $derived(unresolved.some(row => row.what === 'Example transcript'));
  const ready = $derived(seen && movie?.ready && !unresolved.length && !deferred.length && !blocked && !downloads.problem && !downloads.active && !downloads.failures.length && !downloads.rows.blocked.length);
  const status = $derived(ready ? 'Ready' : waiting || running ? 'Still setting up' : movie ? 'Example only' : 'First video');
  const fixes: Record<Step, string> = {
    computers: 'Check computers', projects: 'Check folder', speech: 'Check speech tools', extras: 'Check plugins',
    taste: 'Check taste', language: 'Check language', privacy: 'Check permissions', video: 'Test again',
  };
  let tested = $state(false);
  function release(key: string) { void app.client.releaseMovie(key).catch(() => undefined); }
  async function render() {
    if (running || gone) return;
    tested = true;
    running = true;
    problem = '';
    seen = beforeCut = false;
    if (movie) release(movie.key);
    movie = undefined;
    try {
      const result = await app.client.setupMovie({
        profile: journal.defaults?.profile ?? 'talking-head', language: journal.defaults?.language ?? 'auto',
        captions: journal.defaults?.subtitles !== 'off', speech: requested && !downloads.active,
        models: requested ? downloads.requested : [], features,
      });
      if (gone) release(result.key);
      else movie = result;
    } catch (e) {
      problem = e instanceof Error ? e.message : 'Could not make the example.';
    } finally { running = false; }
  }
  $effect(() => {
    if (!tested && !waiting) untrack(() => void render());
  });
  onDestroy(() => { gone = true; if (movie) release(movie.key); });
  async function files(list: File[]) {
    const invalid = list.map(refusedFile).filter(Boolean);
    if (invalid.length) { problem = invalid.join(' '); return; }
    if (list.length && own) await leave(() => void projectFromFiles(list));
  }
  export function choose() {
    if (own && waitingFiles.length) void files(waitingFiles);
    else if (own) picker?.click();
    else if (app.caps.example) void example?.open();
    else void leave(() => app.go({ view: 'takes', take: null }));
  }
</script>

<div class="video" data-testid="first-video">
  {#if movie}
    <!-- Spoken captions are drawn into the movie by the selected taste. -->
    <!-- svelte-ignore a11y_media_has_caption -->
    <video src={app.client.setupVideo(movie.key) + '#t=0.65'} controls playsinline preload="auto" aria-label="Finished example"
      onseeking={() => beforeCut = false}
      ontimeupdate={(e) => {
        const v = e.currentTarget;
        if (v.paused || v.seeking) return;
        if (v.currentTime < 1.8) beforeCut = true;
        if (v.currentTime > 3 && beforeCut && !v.muted && v.volume > 0) seen = true;
      }}
      onerror={() => problem = 'This window could not play the movie. Try the example project.'}></video>
  {/if}
  <div class="line" role="status">
    <b>{status}</b>
    {#if waiting}<span>Downloads are running. You can choose a video now.</span>
    {:else if running}<span>Cutting and exporting the sample here…</span>
    {:else if movie}<span>{movie.seconds.toFixed(1)} s · {ready ? 'Played across the cut' : movie.ready && !seen ? 'Play with sound across the cut.' : transcript ? 'Made with the example transcript.' : 'Play the finished cut.'}</span>{/if}
  </div>
  {#if problem}
    <p role="alert">{problem}</p>
    <button class="btn sm" onclick={render}>Try again</button>
    <button class="btn ghost sm" onclick={() => repair('computers')}>Check computers</button>
  {/if}
  {#if own}
    <input type="file" multiple hidden aria-label="Choose recordings" accept="video/*,audio/*,.mkv,.mts" bind:this={picker}
      onchange={(e) => { void files([...(e.currentTarget.files ?? [])]); e.currentTarget.value = ''; }} />
    <button class="zone" class:over data-testid="setup-drop" onclick={() => picker?.click()}
      ondragover={(e) => { e.preventDefault(); over = true; }} ondragleave={() => over = false}
      ondrop={(e) => { e.stopPropagation(); e.preventDefault(); over = false; void files([...(e.dataTransfer?.files ?? [])]); }}>
      <Icon name="upload" /> Drop a recording or choose files
    </button>
  {:else}<p>Put your recording in the projects folder on the computer running Rushes.</p>{/if}
  {#if app.caps.example}
    {#if own}<button class="btn ghost sm" disabled={opening} onclick={() => example?.open()}>Try the example project</button>{/if}
    <ExampleDownload bind:this={example} bind:busy={opening} {leave} />
  {/if}
  {#if own && app.caps.imports}
    <button class="btn ghost sm" onclick={() => leave(() => void emptyProject())}>Import from the cloud</button>
  {/if}
  {#if movie}<button class="btn ghost sm" onclick={() => leave(() => app.closeSetup())}>Finish setup</button>{/if}
  {#if movie || deferred.length || blocked}
    <details>
      <summary>All checks and choices</summary>
      {#if blocked}<button class="btn sm" onclick={() => repair('projects')}>Check folder</button>{/if}
      {#each movie?.rows ?? [] as row}
        <div class="result">
          <span>{row.what} · {row.where}<small>{row.state === 'skipped' && !row.text.startsWith('Not tested') ? 'Not tested. ' : ''}{row.text}</small></span>
          {#if row.state !== 'ok' && unresolved.find(r => r.step === row.step) === row}<button class="btn sm" onclick={() => row.step === 'video' ? render() : repair(row.step)}>{fixes[row.step]}</button>{/if}
        </div>
      {/each}
      {#if missing.length}
        <div class="result">
          <span>Tools left for later<small>{missing.map(b => b.title).join(' · ')}</small></span>
          {#if !unresolved.some(r => r.step === 'speech')}<button class="btn sm" onclick={() => repair('speech')}>Check speech tools</button>{/if}
        </div>
      {/if}
      {#each deferred as s}
        {#if !(s.id === 'speech' && missing.length) && !(s.id === 'projects' && blocked)}
          <div class="result">{s.label} · Left for later<button class="btn sm" onclick={() => repair(s.id)}>Review</button></div>
        {/if}
      {/each}
      <button class="btn sm" disabled={waiting || running} onclick={render}>Test again</button>
    </details>
  {/if}
</div>

<style>
  .video { min-width: 0; }
  video { display: block; width: 100%; max-height: min(30dvh, 250px); aspect-ratio: 16 / 9; border-radius: var(--r-md); background: black; }
  .line, .result { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: var(--s-3); padding-block: var(--s-3); }
  .line span, small { font-size: var(--fs-sm); color: var(--c-muted); }
  .result { border-bottom: 1px solid var(--c-line); }
  .result span { flex: 1 1 15rem; }
  small { display: block; }
  .zone { display: flex; align-items: center; justify-content: center; gap: var(--s-3); width: 100%; padding: var(--s-4); border-radius: var(--r-sm); border: 1px dashed var(--c-line-strong); color: var(--c-muted); background: transparent; }
  .zone.over, .zone:hover { color: var(--c-text); background: var(--c-hover); }
  summary { cursor: pointer; color: var(--c-muted); }
  details { margin-block-start: var(--s-3); font-size: var(--fs-sm); }
</style>
