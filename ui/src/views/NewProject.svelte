<script lang="ts">
  // From nothing to a storyboard (#1149). Without a project: a place for a video. With one: a single page with the
  // recording, what the video should be, its shape, length and style, and one button. Everything has a likely answer
  // already, so the button is the only thing that has to be pressed; every choice is saved as it is made.
  import { onMount, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { describeAutonomy, startsLower } from '../lib/autonomy-text';
  import { compareProfiles, fmtBytes } from '../lib/home';
  import { hub } from '../lib/hub.svelte';
  import { takeName } from '../lib/projects';
  import { copying, type HereFile } from '../lib/imports';
  import { serviceInUse } from '../lib/aiServices';
  import { reducedMotion } from '../lib/motion';
  import { shell } from '../lib/shell.svelte';
  import { ABOUT_MOST, lengthChoices, longText } from '../lib/start';
  import { starting } from '../lib/starting.svelte';
  import { StartSession } from '../lib/startSession.svelte';
  import type { CopilotLevel, ProfileRow, TakeFile } from '../lib/types';
  import { leftText, uploads } from '../lib/uploads.svelte';
  import { emptyProject } from '../lib/dropped';
  import CopilotChoice from '../components/CopilotChoice.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import ImportFrom from '../components/ImportFrom.svelte';
  import ModeChip from '../components/ModeChip.svelte';
  import Toolbar from '../components/Toolbar.svelte';
  import DropZone from '../components/start/DropZone.svelte';
  import ShapeLength from '../components/start/ShapeLength.svelte';
  import SpeechLine from '../components/start/SpeechLine.svelte';
  import SubtitleChoice from '../components/SubtitleChoice.svelte';
  import StylePick from '../components/start/StylePick.svelte';
  import UploadRow from '../components/start/UploadRow.svelte';

  let { take = null }: { take?: string | null } = $props();
  // the storyboard of this project asked for a shot: add it and go back there (#849)
  const forBoard = app.route.section === 'footage' && !!app.caps.storyboard;
  const touch = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;

  // App makes this view anew for every project, so the session belongs to one.
  // svelte-ignore state_referenced_locally
  const s = take ? new StartSession(take) : null;

  // ---- the recordings
  let folder = $state(''); let other = $state(0); let listed = $state(false); let filesFailed = $state(false);
  let growing = $state<Set<string>>(new Set()); let importing = $state(false); let refused = $state('');
  let picker = $state<HTMLInputElement | null>(null); let over = $state(false); let announce = $state('');
  let serverFiles = $state.raw<TakeFile[]>([]); // what has arrived
  let before = new Map<string, string>();
  const mine = $derived(take ? uploads.of(take).filter((u) => u.state !== 'done') : []);
  const sending = $derived(!!take && uploads.busy(take));
  /** Every recording with what is known of it: from the server, else from the look at it in this page. */
  const all = $derived.by(() => {
    const here = serverFiles.map((f) => uploads.recording(take!, f));
    const coming = take ? uploads.of(take).filter((u) => ['waiting', 'sending', 'paused', 'done'].includes(u.state)) : [];
    return [...here, ...coming.map((u) => ({
      name: u.as, size: u.size, mtime: 0,
      kind: /\.(wav|flac|m4a|mp3|aac|ogg|opus)$/i.test(u.as) ? 'audio' as const : 'video' as const,
      ...uploads.look(u.id),
    }))];
  });
  const main = $derived(all.filter((f) => f.kind === 'video').sort((a, b) => (b.duration ?? 0) - (a.duration ?? 0) || b.size - a.size)[0] ?? all[0]);
  const footage = $derived(main?.duration ?? null);
  const still = $derived(!main || !take || main.kind !== 'video' ? null : main.still ?? (app.caps.source_media && main.mtime ? app.client.poster(take, main.name) : null));
  let noStill = $state<string | null>(null); // a picture that did not open
  const picture = $derived(still && still !== noStill ? still : null);
  const facts = $derived([all.length === 1 && main!.name !== s?.name ? main!.name : '', longText(footage), main ? fmtBytes(all.reduce((n, f) => n + f.size, 0)) : '', all.length > 1 ? `${all.length} files` : ''].filter(Boolean).join(', '));
  $effect(() => { if (s) s.files = all; });

  async function poll() {
    if (!take) return;
    try {
      const r = await app.client.files(take);
      filesFailed = false; folder = r.path; other = r.other;
      // a file that somebody copies into the folder is ready when it no longer grows; one that this page sent is whole
      const sig = (f: TakeFile) => `${f.size}:${f.mtime}`;
      growing = new Set(r.files.filter((f) => !uploads.sentHere(take!, f) && listed && before.get(f.name) !== sig(f)).map((f) => f.name));
      before = new Map(r.files.map((f) => [f.name, sig(f)]));
      serverFiles = r.files;
      uploads.settle(take, r.files);
      listed = true;
    } catch (e) { filesFailed = true; if (e instanceof ApiError && e.status === 404) { app.toast('error', `There is no project called ${take}`); app.go({ view: 'takes', take: null }); } }
  }
  function add(list: FileList | File[] | null | undefined) {
    if (!take || !list?.length) return;
    const no = uploads.add(take, [...list]);
    refused = no.join(' ');
  }
  const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files');

  // ---- the styles
  let stylesFailed = $state(false);
  async function loadStyles() {
    stylesFailed = false;
    try {
      const rows = await (app.caps.start ? app.client.stylesDrawn() : app.client.profiles());
      autonomy.know(rows);
      if (s) s.styles = rows.filter((p: ProfileRow) => p.name !== 'base').sort((a, b) => compareProfiles(a.name, b.name));
    } catch { stylesFailed = true; }
  }
  $effect(() => { if (s) autonomy.profile = s.styleNow; });

  // ---- one quiet line: what would make the result better
  let noService = $state(false);
  $effect(() => {
    const profile = s?.styleNow;
    if (!profile || !app.caps.ai_services) return;
    let gone = false; // a style that has a choice of its own is not asked again
    app.client.aiServices(profile).then((d) => { if (!gone) noService = !d.own && !serviceInUse(d); }).catch(() => { /* nothing to suggest then */ });
    return () => { gone = true; };
  });

  // ---- the button
  let blocked = $state(''); let copilot = $state<CopilotLevel>('off'); let saving = $state(false);
  let gone = false;
  const waits = $derived(!!take && starting.is(take));
  const waitsFor = $derived(sending ? 'your file' : growing.size || importing ? 'the copy' : '');
  const broken = $derived(serverFiles.filter((f) => f.broken && !growing.has(f.name)));
  const why = $derived(blocked ? blocked : s?.unread ? s.unread : broken.length && broken.length === all.length ? 'Rushes cannot open this recording. Is the file whole?' : !all.length ? (importing ? 'Your recording is being copied.' : mine.some((u) => u.state === 'lost') ? 'Choose your recording again first.' : mine.some((u) => u.state === 'elsewhere') ? 'Your recording is on its way from another window.' : 'Add a recording first.') : '');
  const left = $derived(leftText(mine.reduce<number | null>((n, u) => (u.left === null ? n : (n ?? 0) + u.left), null)));
  async function go(what: 'board' | 'run') {
    if (!take || !s || why || waits || saving) return;
    const project = take; // the page may be left before the answer is here
    saving = true;
    try { await s.settle(); } catch (e) { app.error(e, 'Your choices could not be saved'); return; } finally { saving = false; }
    const profile = s.styleNow; // after the choices are known
    const board = what === 'board' && app.caps.storyboard;
    void starting.begin({ take: project, name: s.name, profile, ...(board ? {} : { run: (now) => runRequestFor(now, autonomy.of(now), app.caps.signoff, copilot, app.caps.storyboard_approval) }) });
  }
  const primary = $derived(app.caps.storyboard ? 'Make storyboard' : 'Make the video');

  // ---- its name, changed where it stands
  let nameText = $state(''); let nameOn = $state(false);
  $effect(() => { if (s && !nameOn) nameText = s.name; });
  function saveName() { nameOn = false; const t = nameText.replace(/\s+/g, ' ').trim(); if (s && t && t !== s.name) s.choose({ name: t }); nameText = s?.name ?? ''; }

  /** Another project that is called the same: most likely the one that was meant. */
  const requested = $derived(s?.requestedName || s?.name);
  const clash = $derived(requested ? (shell.takes.find((t) => t.take !== take && !t.hidden && takeName(t).toLowerCase() === requested.toLowerCase()) ?? null) : null);
  function toClash() {
    const run = clash?.runs[0];
    if (clash) app.go(run ? { view: run.master ? 'review' : 'run', take: clash.take, profile: run.profile, section: undefined } : { view: 'new', take: clash.take });
  }

  // recordings that are with the server already and wait for a project
  let arrived = $state<HereFile[]>([]);
  $effect(() => { if (!take && app.caps.imports) app.client.imports().then((i) => { arrived = i.here ?? []; }, () => undefined); });

  let timer: ReturnType<typeof setTimeout> | undefined;
  let begun = false;
  $effect(() => { if (app.capsLoaded && !begun) { begun = true; untrack(begin); } }); // what this server can do is known a moment after a reload
  onMount(() => () => { gone = true; clearTimeout(timer); s?.close(); });
  function begin() {
    if (!take || !s) return;
    const again = async () => { await poll(); if (!gone) timer = setTimeout(again, document.hidden ? 8000 : sending || !listed ? 1000 : 2000); };
    void s.load().then(() => { if (hub.picked) s.choose({ style: hub.picked }); hub.picked = null; hub.forTake = null; hub.forProfile = ''; }, () => undefined);
    void loadStyles(); void again();
    if (app.caps.imports) void app.client.imports(take).then((i) => { importing = i.files.some(copying); }, () => undefined);
  }
  $effect(() => { document.title = s ? `${s.name} · Rushes` : 'New project · Rushes'; });
  let copied = $state(false);
  async function copyPath() { try { await navigator.clipboard.writeText(folder); copied = true; setTimeout(() => (copied = false), 1600); } catch { const el = document.getElementById('folder-path'); if (el) getSelection()?.selectAllChildren(el); } }
</script>

{#snippet recordings()}
  <div class="files" data-testid="take-files">
    {#each all.length > 1 || growing.size || broken.length ? serverFiles : [] as f (f.name)}
      <p class="file"><Icon name={f.kind === 'audio' ? 'sound' : 'film'} size={14} /><span title={f.name}>{f.name}</span><small class="num">{growing.has(f.name) ? 'being copied' : f.broken ? 'cannot be opened' : [longText(f.duration), fmtBytes(f.size)].filter(Boolean).join(', ')}</small></p>
    {/each}
    {#each mine as u (u.id)}<UploadRow {u} onchoose={() => picker?.click()} />{/each}
    {#if filesFailed && !all.length}<p role="alert">The recordings could not be listed. <button class="btn sm" onclick={poll}>Try again</button></p>{/if}
    {#if refused}<p class="refused" role="alert">{refused}</p>{/if}
  </div>
  {#if app.caps.upload}<button class="btn sm ghost add" onclick={() => picker?.click()}><Icon name="plus" size={14} />{all.length ? 'Add another file' : touch ? 'Choose from this phone' : 'Choose a video'}</button>{/if}
  <input bind:this={picker} hidden type="file" aria-label="Video files" multiple accept="video/*,audio/*,.mkv,.mts" onchange={(e) => { add(e.currentTarget.files); e.currentTarget.value = ''; }} />
  {#if app.caps.imports && take}<ImportFrom {take} bind:busy={importing} onannounce={(text) => (announce = text)} onarrived={poll} />{/if}
{/snippet}

<Toolbar crumbs={[{ label: 'Projects', href: '#/' }, { label: s ? s.name : 'New project' }]} />
<p class="sr-only" role="status">{announce}</p>
{#if app.capsLoaded && !app.caps.new_take}
  <main class="new-project"><EmptyState icon="folder" title="New projects are not available"><p>This server can show existing projects, but it cannot start new ones here.</p><a class="btn" href="#/">Back to projects</a></EmptyState></main>
{:else if !s}
  <main class="new-project bare">
    <DropZone>{#snippet more()}{#if arrived.length}<span class="help" role="status">{arrived.length === 1 ? `${arrived[0].name} is already in your account.` : `${arrived.length} recordings are already in your account.`}</span><button class="btn" onclick={emptyProject}>Use {arrived.length === 1 ? 'it' : 'one of them'}</button>{/if}{/snippet}</DropZone>
  </main>
{:else}
  <main class="new-project" class:over ondragover={(e) => { if (app.caps.upload && hasFiles(e)) { e.preventDefault(); over = true; } }} ondragleave={() => (over = false)} ondrop={(e) => { if (!app.caps.upload || !hasFiles(e)) return; e.preventDefault(); over = false; add(e.dataTransfer?.files); }}>
    <div class="page" class:alone={forBoard}>
      <section class="film" aria-label="Your recording">
        <div class="picture" data-testid="recording">
          {#if picture}<img src={picture} alt="A moment of {main?.name}" onerror={() => (noStill = still)} />
          {:else if !all.length && listed && !importing && app.caps.upload}<button class="none" onclick={() => picker?.click()}><Icon name="upload" size={20} />{touch ? 'Choose from this phone' : 'Drop a video here, or choose one'}</button>
          {:else}<span class="none" aria-hidden="true"><Icon name={main?.kind === 'audio' ? 'sound' : 'film'} size={20} /></span>{/if}
        </div>
        <h1 class="sr-only">{s.name}</h1>
        <div class="named"><input class="name" aria-label="Project name" maxlength="120" autocomplete="off" spellcheck="false" bind:value={nameText} onfocus={() => (nameOn = true)} onblur={saveName} onkeydown={(e) => { if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); } else if (e.key === 'Escape') { nameText = s.name; e.currentTarget.blur(); } }} readonly={!app.caps.start} />{#if app.caps.start}<span aria-hidden="true"><Icon name="pencil" size={14} /></span>{/if}</div>
        {#if clash}<p class="clash" role="status"><span>You already have a project called {requested}.</span><button class="btn sm" onclick={toClash}>{clash.runs.length ? 'Open it' : 'Continue it'}</button></p>{/if}
        <p class="facts num">{facts || (listed ? 'No footage yet' : ' ')}</p>
        {@render recordings()}
        {#if !forBoard && app.caps.start && all.length}
          {#key JSON.stringify(serverFiles.map((f) => [f.name, f.size, f.mtime, f.mark]))}
            <SpeechLine take={s.take} profile={s.styleNow} one={all.length === 1} bind:blocked />
          {/key}
        {/if}
      </section>
      {#if !forBoard}
        <section class="wish" aria-label="Your video">
          {#if app.caps.start}
            <label class="about" for="about">What should this video be?<small>Use English or choose the shape and length below.</small></label>
            <textarea id="about" class="input" rows="3" maxlength={ABOUT_MOST} placeholder={'For example: a 30 second video for my family about our day at the beach. Keep the part where everybody laughs.'} value={s.about} oninput={(e) => s.choose({ about: e.currentTarget.value })}></textarea>
            {#if s.unclearLength}<p role="status">Rushes could not tell how long you want the video, so it left the length unchanged.</p>{/if}
            <ShapeLength still={picture} shape={s.shapeNow} length={s.lengthNow} lengths={lengthChoices(footage, s.lengthNow || null)} told={{ shape: !!s.shapeSaid, length: !!s.lengthSaid }} mine={{ shape: !!s.shape, length: s.length !== null }} over={s.over} cutAway={s.cutAway} onshape={(shape) => s.choose({ shape })} onlength={(length) => s.choose({ length })} />
            {#if s.fresh}
              <SubtitleChoice heading upright={s.shapeNow === 'upright'} value={s.subtitlesNow} lock={s.styleRow?.captionLock} onpick={(subtitles) => s.choose({ subtitles })} />
            {/if}
          {/if}
          <StylePick styles={s.styles} picked={s.styleNow} mine={!!s.style} shape={app.caps.start ? s.shapeNow : 'wide'} failed={stylesFailed} take={s.take} onpick={(style) => s.choose({ style })} onagain={loadStyles} />
          {#if autonomy.lowered}<p class="lowered" data-testid="asks-less"><span>{startsLower(autonomy.level, autonomy.lowered).replace('This profile', 'This style')}</span><button class="btn sm" onclick={() => autonomy.lowered && autonomy.set(autonomy.lowered)}>Work {autonomy.lowered}</button></p>{/if}
          <details class="more" ontoggle={(e) => { if (e.currentTarget.open) e.currentTarget.scrollIntoView?.({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' }); }}><summary>More<Icon name="chevron-down" size={14} /></summary>
            <div class="rows">
              <div><div><b>How often to ask</b><p data-testid="autonomy-says">{describeAutonomy(autonomy.level, null).text}</p></div><ModeChip inline={shell.phone} /></div>
              {#if app.caps.copilot}<div><div><b>Co-pilot</b><p>Looks at the finished edit and suggests changes.</p></div><CopilotChoice named={false} take={s.take} profile={s.styleNow} bind:level={copilot} /></div>{/if}
              {#if app.caps.storyboard && autonomy.level === 'hands-off'}<div><div><b>Without a storyboard</b><p>Rushes makes the whole video by itself, and asks nothing.</p></div><button class="btn" disabled={!!why || waits} onclick={() => go('run')}>Make the video now</button></div>{/if}
              {#if folder && !touch}<div><div><b>The project’s folder</b><p>Files copied into it show up here by themselves.</p><code id="folder-path" class="mono">{folder}</code></div><button class="btn" onclick={copyPath}>{copied ? 'Copied' : 'Copy the path'}</button></div>{/if}
            </div>
          </details>
        </section>
      {/if}
    </div>
    <footer class="nav">
      <p class="quiet" role="status">
        {#if waits && waitsFor}<span>It starts by itself when {waitsFor} is here{left ? `, ${left}` : ''}. You can look around meanwhile.</span> <button class="btn sm ghost" onclick={() => take && starting.takeBack(take)}>Don’t start yet</button>
        {:else if why}{why}
        {:else if noService && s.about.trim()}An AI service follows your words better. <a href="#/ai">Choose one</a>
        {:else if noService}An AI service finds a better story. <a href="#/ai">Choose one</a>{/if}
      </p>
      <span class="saved" data-testid="saved">{s.saving}</span>
      {#if forBoard}<button class="btn primary" disabled={sending || !listed} onclick={() => app.go({ view: 'storyboard', take, section: undefined })}>Back to the storyboard</button>
      {:else}<a class="btn ghost" href="#/">Finish later</a><button class="btn primary" data-command="start.make" aria-disabled={!!why || waits || saving} aria-busy={waits || saving} onclick={() => go('board')}>{waits ? (waitsFor ? 'Waiting for the file' : 'Starting') : primary}</button>{/if}
    </footer>
    {#if over}<div class="dropping" aria-hidden="true"><p><Icon name="upload" size={20} />Drop to add this to the project</p></div>{/if}
  </main>
{/if}

<style>
  .new-project { position: relative; flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .bare { padding: var(--s-8); overflow: auto; }
  .help { align-self: center; color: var(--c-muted); }
  /* the page scrolls, the bar below it does not: it covers nothing */
  .page { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(280px, 380px) minmax(0, 720px); justify-content: center; align-items: start; gap: var(--s-10); overflow: auto; padding: var(--s-8); }
  .page.alone { grid-template-columns: minmax(0, 480px); }
  .film { position: sticky; top: 0; min-width: 0; }
  .picture { display: grid; place-items: center; overflow: hidden; aspect-ratio: 16 / 9; border-radius: var(--r-md); background: var(--c-raised); }
  .picture img { display: block; width: 100%; height: 100%; min-height: 0; object-fit: contain; background: black; }
  .none { display: flex; align-items: center; justify-content: center; gap: var(--s-4); width: 100%; height: 100%; padding: var(--s-6); border: 0; background: transparent; color: var(--c-muted); }
  button.none:hover { background: var(--c-hover); color: var(--c-text); }
  .named { position: relative; margin: var(--s-5) calc(-1 * var(--s-4)) 0; } .named span { position: absolute; right: var(--s-4); top: 0; bottom: 0; display: grid; place-items: center; color: var(--c-faint); pointer-events: none; }
  .name { width: 100%; height: auto; padding: var(--s-1) var(--s-9) var(--s-1) var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); text-overflow: ellipsis; }
  .name:hover:not([readonly]), .name:focus { background: var(--c-raised); }
  .clash { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); margin: var(--s-2) 0; }
  .facts { min-height: var(--lh-md); margin: 0; color: var(--c-muted); overflow-wrap: anywhere; }
  .files { margin-top: var(--s-4); }
  .file { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-sm); margin: 0; }
  .file span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .file small { flex: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .file :global(svg) { flex: none; color: var(--c-faint); }
  .refused { margin: var(--s-4) 0; color: var(--c-danger); }
  .add { margin: var(--s-2) 0 var(--s-5) calc(-1 * var(--s-4)); }
  .wish { display: flex; flex-direction: column; gap: var(--s-8); min-width: 0; }
  .about { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 var(--s-4); margin-bottom: calc(-1 * var(--s-6)); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: 600; }
  .about small { color: var(--c-muted); font-size: var(--fs-sm); font-weight: 450; }
  textarea { width: 100%; height: auto; min-height: 76px; padding: var(--s-4) var(--s-5); line-height: var(--lh-md); resize: vertical; field-sizing: content; max-height: 40vh; }
  .lowered { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); margin: calc(-1 * var(--s-5)) 0 0; }
  .more { border-top: 1px solid var(--c-line); }
  summary { display: flex; align-items: center; justify-content: space-between; min-height: var(--h-touch); color: var(--c-muted); font-weight: 550; list-style: none; cursor: pointer; }
  summary:hover { color: var(--c-text); } summary::-webkit-details-marker { display: none; }
  summary :global(svg) { transition: transform var(--m-fast) var(--ease); } .more[open] summary :global(svg) { transform: rotate(180deg); }
  .rows > div { display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); padding: var(--s-5) 0; border-top: 1px solid var(--c-line); }
  .rows > div > div:first-child { min-width: 0; } .rows p { margin: 0; color: var(--c-muted); } .rows b { font-weight: 550; } .rows .btn { flex: none; }
  code { display: block; margin-top: var(--s-2); overflow-wrap: anywhere; color: var(--c-muted); font-size: var(--fs-sm); }
  .nav { flex: none; display: flex; align-items: center; justify-content: flex-end; gap: var(--s-4); min-height: 56px; padding: var(--s-4) max(var(--s-8), calc((100% - 1140px) / 2)); border-top: 1px solid var(--c-line); background: var(--c-surface); }
  .quiet { flex: 1; min-width: 0; margin: 0; color: var(--c-muted); } .quiet a { color: var(--c-text); }
  @media (pointer: coarse) { .quiet:has(a) { display: flex; flex-wrap: wrap; align-items: center; column-gap: var(--s-2); } .quiet a { display: inline-block; padding-block: calc((var(--h-touch) - 1lh) / 2); } }
  .saved { min-width: 48px; color: var(--c-faint); font-size: var(--fs-sm); text-align: right; }
  .dropping { position: absolute; z-index: 20; inset: var(--s-4); display: grid; place-items: center; border: 1px dashed var(--c-line-strong); border-radius: var(--r-md); background: var(--c-smoke); pointer-events: none; }
  .dropping p { display: flex; align-items: center; gap: var(--s-4); padding: var(--s-4) var(--s-6); border-radius: var(--r-sm); background: var(--c-raised); }
  @media (max-width: 1099px) { .page { gap: var(--s-8); grid-template-columns: minmax(240px, 300px) minmax(0, 1fr); } }
  @media (max-width: 760px) {
    .bare { padding: var(--s-6); }
    .page, .page.alone { grid-template-columns: minmax(0, 1fr); gap: var(--s-7); padding: var(--s-6); }
    .film { position: static; }
    .rows > div { flex-wrap: wrap; }
    .nav { flex-wrap: wrap; padding: var(--s-4) var(--s-6); } .quiet { flex: 1 0 100%; } .quiet:empty { display: none; } .saved { margin-right: auto; text-align: left; }
  }
</style>
