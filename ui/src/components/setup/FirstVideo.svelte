<script lang="ts">
  import { onDestroy, untrack } from 'svelte';
  import { app } from '../../lib/app.svelte';
  import { steps, type FirstSetup, type Step, type SetupMovie } from '../../lib/firstSetup';
  import { downloads } from '../../lib/setupDownloads.svelte';
  import { pluginNames } from '../../lib/plugins';
  import { refusedFile } from '../../lib/uploads.svelte';
  import { emptyProject, projectFromFiles } from '../../lib/dropped';
  import ExampleDownload from '../start/ExampleDownload.svelte';
  import Icon from '../Icon.svelte';
  import ProductLogo from '../ProductLogo.svelte';

  let { journal, features, repair, leave, blocked, own, waitingFiles }: {
    journal: FirstSetup; features: string[]; repair: (step: Step) => void; leave: (show: () => void) => Promise<void>;
    blocked: boolean; own: boolean; waitingFiles: File[];
  } = $props();
  const original = new URL('../../../../examples/example-interview/setup.mp4', import.meta.url).href;
  let movie = $state.raw<SetupMovie>();
  let problem = $state('');
  let running = $state(false);
  let player = $state<HTMLVideoElement>();
  let paused = $state(true);
  let muted = $state(false);
  let position = $state(0);
  const elapsed = (time: number) => '0:' + String(Math.floor(time)).padStart(2, '0');
  function toggle() {
    if (!player) return;
    if (!player.paused) player.pause();
    else void player.play().catch(() => problem = 'Could not play the example. Try again.');
  }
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
  const unavailable = $derived((journal.features ?? []).filter(id => !features.includes(id)).map(id => pluginNames.get(id)));
  const transcript = $derived(unresolved.some(row => row.what === 'Example transcript'));
  const ready = $derived(seen && movie?.ready && !unavailable.length && !unresolved.length && !deferred.length && !blocked && !downloads.problem && !downloads.active && !downloads.failures.length && !downloads.rows.blocked.length);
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
    paused = true;
    position = 0;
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
    <div class="player">
      <button class="screen" tabindex="-1" onclick={toggle} aria-label={paused ? 'Play' : 'Pause'}>
        <!-- The exported movie includes the captions. All controls are outside its picture. -->
        <!-- svelte-ignore a11y_media_has_caption -->
        <video bind:this={player} src={app.client.setupVideo(movie.key) + '#t=0.8'} playsinline preload="auto" aria-label="Finished example"
          bind:paused bind:muted onseeking={() => beforeCut = false}
          ontimeupdate={(e) => {
            const v = e.currentTarget;
            position = v.currentTime;
            if (v.paused || v.seeking) return;
            if (v.currentTime < 1.8) beforeCut = true;
            if (v.currentTime > 4.1 && beforeCut && !v.muted && v.volume > 0) seen = true;
          }}
          onerror={() => problem = 'This window could not play the movie. Try the example project.'}></video>
      </button>
      <div class="transport">
        <button class="btn ghost" aria-label={paused ? 'Play example' : 'Pause example'} onclick={toggle}><Icon name={paused ? 'play' : 'pause'} size={18} /></button>
        <span class="num">{elapsed(position)}</span>
        <input type="range" aria-label="Example position" min="0" max={movie.seconds} step={0.01} value={position}
          oninput={e => { if (player) player.currentTime = e.currentTarget.valueAsNumber; }} />
        <span class="num">{elapsed(movie.seconds)}</span>
        <button class="btn ghost" aria-label={muted ? 'Unmute example' : 'Mute example'} onclick={() => muted = !muted}><Icon name={muted ? 'sound-off' : 'sound'} size={18} /></button>
        {#if document.fullscreenEnabled}<button class="btn ghost" aria-label="Full screen" onclick={() => player?.requestFullscreen()}><Icon name="expand" /></button>{/if}
      </div>
    </div>
  {:else if running || waiting}
    <div class="player">
      <video src={original + '#t=0.8'} playsinline muted preload="auto" aria-label="Original interview"></video>
    </div>
  {/if}
  <div class="line" role="status">
    {#if waiting}<span>Downloads are running. You can choose a video now.</span>
    {:else if running}<span>Cutting and captioning the interview on this computer…</span>
    {:else if movie}
      <span>{ready ? 'Your edit is ready.' : movie.ready && !seen ? 'Play the video with sound to check the cut.' : transcript ? 'Rushes used the interview transcript for this edit.' : 'Play the finished interview.'}</span>
    {/if}
  </div>
  {#if !downloads.installingPlugins && unavailable.length}
    <p class="fallback" role="status">Unavailable for now · {unavailable.join(', ')}. You can edit with the built-in tools.
      <button class="btn ghost sm" onclick={() => repair('extras')}>Review plugins</button>
    </p>
  {/if}
  {#if problem}
    <p role="alert">{problem}</p>
    <button class="btn sm" onclick={render}>Try again</button>
    <button class="btn ghost sm" onclick={() => repair('computers')}>Check computers</button>
  {/if}
  {#if own}
    <input type="file" multiple hidden aria-label="Choose recordings" accept="video/*,audio/*,.mkv,.mts" bind:this={picker}
      onchange={(e) => { void files([...(e.currentTarget.files ?? [])]); e.currentTarget.value = ''; }} />
    <button class="zone" aria-label="Choose a video" class:over data-testid="setup-drop" onclick={() => picker?.click()}
      ondragover={(e) => { e.preventDefault(); over = true; }} ondragleave={() => over = false}
      ondrop={(e) => { e.stopPropagation(); e.preventDefault(); over = false; void files([...(e.dataTransfer?.files ?? [])]); }}>
      <Icon name="upload" size={23} /> Drop your video here or choose a file
    </button>
  {:else}<p>Put your recording in the projects folder on the computer running Rushes.</p>{/if}
  {#if app.caps.example}
    <button class="btn ghost sm" disabled={opening} onclick={() => example?.open()}>Try the example project</button>
    <ExampleDownload bind:this={example} bind:busy={opening} {leave} />
  {/if}
  {#if own && app.caps.imports}
    <button class="btn ghost sm" onclick={() => leave(() => void emptyProject())}>Import from the cloud</button>
  {/if}
  {#if movie || deferred.length || blocked}
    <details ontoggle={e => { if (e.currentTarget.open) e.currentTarget.scrollIntoView({ block: 'nearest' }); }}>
      <summary>All checks and choices</summary>
      <b>{status}</b>
      {#if blocked}<button class="btn sm" onclick={() => repair('projects')}>Check folder</button>{/if}
      {#each movie?.rows ?? [] as row}
        {@const plugin = row.step === 'extras' && [...pluginNames].find(([, name]) => name === row.what)?.[0]}
        <div class="result">
          <span>{#if plugin}<ProductLogo id={plugin} size={16} inline />{/if}{row.what} · {row.where}<small>{row.state === 'skipped' && !row.text.startsWith('Not tested') ? 'Not tested. ' : ''}{row.text}</small></span>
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
  .player { border-radius: var(--r-lg); background: var(--c-surface); overflow: hidden; }
  .screen { display: block; width: 100%; border: 0; padding: 0; background: black; cursor: pointer; }
  video { display: block; width: 100%; aspect-ratio: 16/9; object-fit: contain; }
  .transport { display: flex; align-items: center; gap: var(--s-3); font-size: var(--fs-sm); }
  .transport input { flex: 1; min-width: 0; accent-color: var(--c-text); }
  .transport button { padding: 0; width: var(--h-touch); min-height: var(--h-touch); }
  .line { text-align: center; }
  .line span { width: 100%; }
  .video > .btn { color: var(--c-muted); }
  .line, .result { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: var(--s-3); padding-block: var(--s-3); }
  .line span, small, .fallback { font-size: var(--fs-sm); color: var(--c-muted); }
  .fallback { text-align: center; margin-block-end: var(--s-3); }
  .result { border-bottom: 1px solid var(--c-line); }
  .result span { flex: 1 1 15rem; }
  small { display: block; }
  .zone { display: flex; align-items: center; justify-content: center; gap: var(--s-3); width: 100%; padding: var(--s-8) var(--s-6); border-radius: var(--r-lg); border: 1px dashed var(--c-line-strong); color: var(--c-text); background: var(--c-surface); margin: var(--s-2) 0 var(--s-3); }
  .zone.over, .zone:hover { color: var(--c-text); background: var(--c-hover); }
  summary { cursor: pointer; color: var(--c-muted); }
  details { margin-block-start: var(--s-3); scroll-margin-block: var(--s-5); font-size: var(--fs-sm); }
  @media (min-width: 601px) { details:not([open]) { float: right; } }
  @media (max-width: 600px) { .video { text-align: center; } .transport { gap: var(--s-1); } .result { text-align: start; } }
</style>
