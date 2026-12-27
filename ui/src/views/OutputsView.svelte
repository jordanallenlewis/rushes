<script lang="ts">
  // Save directly to disk. Uploading is a separate action.
  import { matchLine } from '../lib/storyboard';
  import { mainRecording } from '../lib/sources';
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { commands } from '../lib/commands.svelte';
  import { dragOut, nativeShell } from '../lib/platform';
  import { shell } from '../lib/shell.svelte';
  import type { Session } from '../lib/session.svelte';
  import type { TakeRuns } from '../lib/takeRuns.svelte';
  import { jobSkills, bytes, diskPath, videoName, fileName, fileUrl, gateLine, groupOf, generatedNote, thumbnailInfo, thumbnailSummary, itemSize, KNOWN_TEXT, loadOutputs, outputItems, shareLink, shortText, srtCues, type ItemGroup, type Loaded, type OutputFile, type OutputItem, folderName } from '../lib/outputs';
  import { fmtTime } from '../lib/runModel';
  import { openRequest, outputTarget } from '../lib/openRequest.svelte';
  import { reducedMotion } from '../lib/motion';
  import Loading from '../components/Loading.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import ModelNotice from '../components/ModelNotice.svelte';
  import ProjectMenu from '../components/ProjectMenu.svelte';
  import Player from '../components/Player.svelte';
  import ShortsChooser from '../components/ShortsChooser.svelte';

  let { s, runs, ready, onrepeat, onbuild, readOnly = false }: { s: Session; runs: TakeRuns; ready?: boolean; onrepeat?: () => void; onbuild?: () => Promise<void>; readOnly?: boolean } = $props();
  const take = $derived(s.take);
  const profile = $derived(s.profile);

  let out = $state<Loaded | null>(null);
  let failed = $state(false);
  let readingTitle = $state(true);
  let texts = $state<Record<string, string>>({});
  const qa = $derived.by(() => {
    if (!s.qa) return null;
    const gates = Object.entries(s.qa.gates ?? {});
    return { gates, skills: jobSkills(s.qa.ai_jobs), ok: s.qa.pass ?? gates.every(([, pass]) => pass) };
  });
  let checks = $state<HTMLDetailsElement>();
  let checksOpen = $state(false);
  $effect(() => { if (qa && !qa.ok) checksOpen = true; });
  $effect(() => {
    if (s.openChecks && checks) {
      s.openChecks = false;
      checksOpen = true;
      checks.querySelector('summary')?.focus();
      checks.scrollIntoView({ block: 'nearest' });
    }
  });

  const TEXT_LIMIT = 256 * 1024; // a text file up to this size is shown; a larger one is named
  const wanted = (f: OutputFile) => /(description\.txt|meta\.json|thumbnails\.json|captions\.srt|short_\d+\.txt)$/.test(f.path);
  let listing = 0;
  async function read(f: OutputFile, turn = listing) {
    if (f.path in texts || !out?.text) return;
    if (/short_\d+\.txt$/.test(f.path)) {
      const video = out.files.find((v) => v.kind === 'video' && shortText(v.path) === f.path);
      if (!video || (f.mtime != null && video.mtime != null && f.mtime < video.mtime)) return;
    }
    try {
      const r = await fetch(fileUrl(app.client, take, profile, f.path, false), { cache: 'no-store' });
      if (!r.ok) return;
      const text = await r.text();
      if (turn === listing) texts[f.path] = text;
    } catch {
      /* shown as a plain file */
    }
  }
  async function load() {
    const turn = ++listing;
    try {
      const latest = await loadOutputs(app.client, take, profile);
      if (turn !== listing) return;
      texts = {};
      readingTitle = true;
      out = latest;
      failed = false;
    } catch (e) {
      if (turn !== listing) return;
      texts = {};
      failed = true;
      app.error(e, 'Could not list the outputs');
      return;
    }
    // Start the player at once, but never offer a temporary filename while the
    // title or the person's corrections are still on their way.
    const words = out.files.filter(f => groupOf(f.path) === 'words');
    await Promise.all(words.map(f => read(f, turn)));
    if (turn !== listing) return;
    readingTitle = false;
    for (const f of out.files) {
      if (turn !== listing) return;
      if (wanted(f) && !words.includes(f)) await read(f, turn);
    }
  }

  // ---- the list and what is selected in it
  const draftOk = $derived(!!runs.row(profile)?.draft && app.caps.draft);
  const items = $derived(outputItems(out?.files ?? [], draftOk, app.caps.shorts));
  let moreFiles = $state(false);
  $effect(() => { if (current?.group === 'Files') moreFiles = true; });
  const GROUPS: ItemGroup[] = ['Video', 'Package', 'Files'];
  let pick = $state<string | null>(null);
  let sub = $state(0); // which file of a row with several: the thumbnail, the caption format, the words file
  const current = $derived(items.find((i) => i.id === pick) ?? items[0] ?? null);
  const file = $derived(current?.files[Math.min(sub, Math.max(0, current.files.length - 1))] ?? null);
  const live = $derived(!!(out?.running || s.active));
  const missingText = $derived(out && !out.text ? KNOWN_TEXT : []);
  const passed = $derived(qa?.gates.filter(([, pass]) => pass).length ?? 0);
  // a result card asked for this output (#42): select its row once the listing has it
  $effect(() => {
    const want = openRequest.output;
    const hit = want ? outputTarget(want, items) : null;
    if (!hit) return;
    openRequest.take('output');
    pick = hit.id;
    sub = hit.sub;
  });
  function select(id: string, focus = false) {
    if (items.find(i => i.id === id)?.group === 'Files') moreFiles = true;
    if (id !== current?.id) {
      sub = id === 'thumbnails' ? Math.max(0, items.find(x => x.id === id)?.files.findIndex(x => x.path === chosenPath) ?? 0) : 0;
      changing = null;
    }
    pick = id;
    if (focus) void tick().then(() => document.querySelector<HTMLElement>('.olist [aria-current="true"]')?.focus());
  }
  /** In a narrow window the files are under what they show: a press brings that back into view. */
  async function show(id: string) {
    select(id);
    if (!matchMedia('(max-width: 1099px)').matches) return;
    await tick();
    document.querySelector('.outputs > .pane')?.scrollIntoView({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' });
  }
  function listKey(e: KeyboardEvent) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
    e.preventDefault();
    const at = items.findIndex((i) => i.id === current?.id);
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : Math.min(items.length - 1, Math.max(0, at + (e.key === 'ArrowDown' ? 1 : -1)));
    if (items[next]) select(items[next].id, true);
  }
  const thumbOf = (path: string) => fileUrl(app.client, take, profile, path);
  // a text file is read when its row is opened
  $effect(() => {
    if (current?.kind === 'file' && file && (file.kind === 'text' || file.kind === 'json') && (file.size ?? 0) <= TEXT_LIMIT) void read(file);
  });

  // ---- the player: the same transport as Review, with a scrubber
  let player = $state<Player>();
  let duration = $state(0); let muted = $state(false);
  // picture sizes, read from each picture or video as it loads
  let dims = $state<Record<string, { w: number; h: number }>>({});
  const natural = $derived(dims[file?.path ?? current?.id ?? ''] ?? null);
  const sized = (e: Event, key: string) => { const el = e.currentTarget as HTMLImageElement; dims[key] = { w: el.naturalWidth, h: el.naturalHeight }; };
  const videoUrl = $derived(
    current?.kind !== 'video' ? null : current.id === 'out/master.mp4' ? app.client.media(take, profile, 'master', { run: s.video || undefined }) : current.id === 'draft' ? app.client.media(take, profile, 'draft') : fileUrl(app.client, take, profile, current.id),
  );
  $effect(() => { void videoUrl; duration = 0; });

  // ---- the words
  const meta = $derived.by(() => {
    try {
      if (!texts['out/meta.json']) return null;
      const raw = JSON.parse(texts['out/meta.json']) as { thumbnail?: string; footage_credits?: string; title?: string; description?: string; tags?: string[]; snippet?: { title?: string; description?: string; tags?: string[] } };
      return { thumbnail: raw.thumbnail, credits: raw.footage_credits, title: raw.title ?? raw.snippet?.title, description: raw.description ?? raw.snippet?.description, tags: raw.tags ?? raw.snippet?.tags ?? [] };
    } catch {
      return null;
    }
  });
  const fields = $derived(s.edits?.view?.export ?? {});
  const desc = $derived(texts['out/description.txt'] ?? '');
  const title = $derived(s.edits.text.title ?? fields.title ?? meta?.title ?? desc.split('\n')[0] ?? '');
  const missingDescription = $derived(meta?.description == null && !desc);
  const packaged = $derived(meta?.description ?? desc.split('\n').slice(2).join('\n').trim());
  const credits = $derived(meta?.credits ?? packaged.match(/(?:^|\n\n)(Footage\n[\s\S]+)$/)?.[1] ?? '');
  const editable = $derived(s.edits.text.description ?? fields.description ??
    (credits && packaged.endsWith(credits) ? packaged.slice(0, -credits.length).trimEnd() : packaged));
  const body = $derived(credits && !editable.trimEnd().endsWith(credits) ? [editable, credits].filter(Boolean).join('\n\n') : editable);
  /** A Short that shows pictures of others has a text of its own, with their credit: title, empty line, description. */
  const shortBody = $derived(current?.kind === 'video' ? (texts[shortText(current.id)] ?? '').split('\n').slice(2).join('\n').trim() : '');
  const generated = $derived(generatedNote(texts['out/meta.json']));
  const thumbInfo = $derived(thumbnailInfo(texts['out/thumbnails.json']));
  const fewer = $derived(thumbnailSummary(texts['out/thumbnails.json']));
  const cues = $derived(srtCues(texts['out/captions.srt'] ?? ''));

  // ---- what can be done with the selected file
  const outdir = $derived(runs.row(profile)?.outdir ?? null);
  const pathOf = (f: OutputFile) => diskPath(outdir, f.path);
  const MIME: Record<string, string> = { video: 'video/mp4', image: 'image/jpeg', json: 'application/json', text: 'text/plain' };
  async function copy(text: string, what: string) {
    try {
      await navigator.clipboard.writeText(text);
      app.toast('ok', `Copied ${what}`);
    } catch {
      app.toast('error', `Could not copy ${what}`);
    }
  }
  async function copyShort() {
    if (!current) return;
    const path = shortText(current.id);
    const text = out?.files.find((f) => f.path === path);
    if (!text) return;
    const before = texts[path];
    delete texts[path];
    await read(text);
    if (!current || shortText(current.id) !== path) return;
    if (before !== texts[path]) {
      app.toast('error', 'The description changed or is missing, so nothing was copied.');
      return;
    }
    await copy(shortBody, 'the description');
  }
  async function reveal() {
    if (nativeShell?.reveal && file) return nativeShell.reveal(pathOf(file));
    try {
      const r = await app.client.openFolder(take, profile, 'out');
      app.toast('ok', `Opened the folder “${fileName(r.path.replaceAll('\\', '/').replace(/\/+$/, ''))}”`);
    } catch (e) {
      app.error(e, 'Could not open the output folder');
    }
  }
  const copyPath = () => file && copy(pathOf(file), `the path of ${fileName(file.path)}`);
  const copyLink = () => file && copy(shareLink(fileUrl(app.client, take, profile, file.path)), `the link to ${fileName(file.path)}`);
  const canServe = (f: OutputFile) => f.kind === 'video' || f.kind === 'image' || !!out?.text;
  const more = $derived(!file ? [] : [
    ...(app.caps.open_folder || nativeShell?.reveal ? [{ label: 'Reveal in folder', icon: 'folder', run: () => void reveal() }] : []),
    { label: 'Copy path', icon: 'copy', run: () => void copyPath() },
    ...(canServe(file) ? [{ label: 'Copy link', icon: 'link', run: () => void copyLink() }, { label: 'Open in a new tab', icon: 'eye', run: () => window.open(fileUrl(app.client, take, profile, file.path), '_blank', 'noopener') }] : []),
  ]);
  function drag(e: DragEvent, item: OutputItem) {
    const f = item.files[0];
    if (!f || !canServe(f)) return e.preventDefault();
    dragOut(e, { name: fileName(f.path), mime: MIME[f.kind] ?? 'application/octet-stream', url: fileUrl(app.client, take, profile, f.path, true), path: outdir ? pathOf(f) : null });
  }

  const master = $derived(current?.id === 'out/master.mp4');
  const canChange = $derived(app.caps.export_edits && !readOnly);
  const chosen = $derived([fields.thumbnail, Number(meta?.thumbnail?.match(/thumbnail_(\d+)/)?.[1]), 1]
    .find(n => n && out?.files.some(f => f.path === 'out/thumbnail_' + n + '.jpg')));
  const chosenPath = $derived('out/thumbnail_' + chosen + '.jpg');
  const chosenFile = $derived(current?.kind === 'thumbnails' ? current.files.find(x => x.path === chosenPath) ?? file : file);
  const naming = $derived(readingTitle || (app.caps.export_edits && !s.edits.view && !s.edits.failed));
  const name = $derived(videoName(title || runs.row(profile)?.title || take));
  const saveText = $derived(current?.kind === 'words' && (title || body));
  const saveUrl = $derived((naming && master) || ((naming || missingDescription) && current?.kind === 'words') ? null
    : saveText ? 'data:text/plain;charset=utf-8,' + encodeURIComponent(title + '\n\n' + body + '\n')
    : chosenFile && canServe(chosenFile) ? fileUrl(app.client, take, profile, chosenFile.path, true) : null);
  const saveName = $derived(master ? name : saveText ? 'description.txt' : chosenFile ? fileName(chosenFile.path) : '');
  const saveLabel = $derived(master ? (!ready || live ? 'Save previous video' : 'Save video') : current?.kind === 'thumbnails' ? 'Save thumbnail' :
    current?.kind === 'captions' ? 'Save captions' : saveText ? 'Save texts' : current?.kind === 'video' ? 'Save Short' : 'Save file');
  let download = $state<HTMLAnchorElement>();
  let changing = $state<'text' | 'frame' | null>(null);
  let headline = $state('');
  let frame = $state(0);
  const source = $derived(mainRecording(s.sources, s.sources.find(x => x.role === 'main')?.duration ?? 0));
  function changeThumbnail(i: number, field: 'text' | 'frame') {
    sub = i;
    changing = field;
    const info = thumbInfo[pictures[i].path];
    const manual = pictures[i].path === 'out/thumbnail_1.jpg';
    headline = (manual && fields.text) || info?.text || title;
    frame = (manual ? fields.frame : undefined) ?? info?.source_t ?? 0;
  }

  // ---- Peek: the selected thumbnail (or picture) at full size
  let peek = $state(false);
  const pictures = $derived(current?.kind === 'thumbnails' || current?.kind === 'image' ? current.files : []);
  function peekKey(e: KeyboardEvent) {
    if (e.key === 'Escape' || e.key === ' ' || e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); peek = false; }
    else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); sub = (sub + (e.key === 'ArrowRight' ? 1 : -1) + pictures.length) % pictures.length; }
  }
  function stepThumb(e: KeyboardEvent) {
    if (e.target instanceof HTMLInputElement || e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    sub = (sub + (e.key === 'ArrowRight' ? 1 : -1) + pictures.length) % pictures.length;
    void tick().then(() => document.querySelector<HTMLElement>('.grid3 [aria-pressed="true"]')?.focus());
  }

  $effect(() => { void s.video; void load(); });
  $effect(() => { shell.slots = out ? { item } : {}; });
  onMount(() => {
    // A run still going: look again every few seconds; a finished one is read once.
    const timer = setInterval(() => {
      if (out?.running || s.active) void load();
    }, 4000);
    const off = commands.register([
      { id: 'outputs.export', title: 'Save the selected output', group: 'Outputs', keys: 'Mod+E', icon: 'down', hint: 'Export', aliases: ['save', 'download', 'quick export'], when: () => !!saveUrl, run: () => download?.click() },
      { id: 'outputs.reveal', title: 'Reveal the selected output in its folder', group: 'Outputs', keys: 'Mod+Shift+R', icon: 'folder', aliases: ['open folder', 'finder', 'explorer'], when: () => !!file && (app.caps.open_folder || !!nativeShell?.reveal), run: () => void reveal() },
      { id: 'outputs.copy-path', title: 'Copy the path of the selected output', group: 'Outputs', keys: 'Mod+Shift+C', icon: 'copy', when: () => !!file, run: () => void copyPath() },
      { id: 'outputs.copy-link', title: 'Copy a link to the selected output', group: 'Outputs', icon: 'link', when: () => !!file && canServe(file), run: () => void copyLink() },
      { id: 'outputs.play', title: 'Play or pause', group: 'Outputs', keys: 'Space / K', icon: 'play', hint: 'Play', when: () => current?.kind === 'video', run: () => player?.toggle() },
      { id: 'outputs.peek', title: 'Peek: the selected picture at full size', group: 'Outputs', keys: 'Space', icon: 'eye', hint: 'Peek', when: () => pictures.length > 0 && !peek, run: () => (peek = true) },
    ]);
    return () => { clearInterval(timer); off(); shell.slots = {}; };
  });
  const exportKeys = $derived(commands.shown('outputs.export', 'Mod+E'));
</script>

<!-- the inspector's Item tab: what the selected file is -->
{#snippet item()}
  <div class="about">
    {#if current}
      <h3>{current.label}</h3>
      {#if file}
        <dl>
          <dt>File</dt><dd class="mono">{fileName(file.path)}</dd>
          <dt>Size</dt><dd class="num">{bytes(file.size) || 'Not known'}</dd>
          {#if current.kind === 'video' && duration}<dt>Length</dt><dd class="num">{fmtTime(duration)}</dd>{/if}
          {#if natural}<dt>Picture</dt><dd class="num">{natural.w} × {natural.h}</dd>{/if}
          {#if file.mtime}<dt>Written</dt><dd class="num">{new Date(file.mtime * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</dd>{/if}
          <dt>Folder</dt><dd class="mono path">{folderName(outdir, file.path)}</dd>
        </dl>
        {#if current.kind === 'thumbnails'}
          {@const line = gateLine(thumbInfo[file.path])}
          {#if line}<p class="gate" class:bad={line.bad}>{line.text}</p>{/if}
          {#if !canChange}{#each thumbInfo[file.path]?.needs_a_look_reasons ?? [] as why (why)}<p class="hint">{why}</p>{/each}{/if}
        {/if}
      {:else if current.kind === 'choose'}
        <p class="dim">Each Short runs from its first to its last sentence in the finished video.</p>
      {:else}
        <p class="dim">The finished video replaces this preview.</p>
      {/if}
      {#if current.id === 'out/master.mp4' && qa}<p class="gate" class:bad={!qa.ok}>{passed} of {qa.gates.length} checks passed</p>{/if}
    {:else}
      <p class="dim">Select an output to see what it is.</p>
    {/if}
  </div>
{/snippet}

{#if failed && !out}
  <div class="fill">
    <EmptyState icon="warn" title="Could not load the video and its files">
      <p>Your footage is safe.</p>
      <button class="btn primary" onclick={load}>Try again</button>
    </EmptyState>
  </div>
{:else if !out}
  <Loading onretry={load} />
{:else if !out.files.length && !live}
  <div class="fill">
    <EmptyState icon="film" title="Nothing made yet">
      <p>Your video, thumbnails, Shorts and captions will appear here.</p>
      <button class="btn primary" onclick={() => app.go({ view: 'edit' })}>Back to Edit</button>
    </EmptyState>
  </div>
{:else}
  <div class="outputs" aria-busy={!out}>
    <nav class="olist" aria-label="Outputs">
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div class="scroll" onkeydown={listKey}>
        {#each GROUPS as group (group)}
          {@const rows = items.filter((i) => i.group === group)}
          {#if rows.length}
            {#snippet links()}
              <ul>
                {#each rows as it (it.id)}
                  <li>
                    <button class="orow" aria-current={current?.id === it.id ? 'true' : undefined} tabindex={current?.id === it.id ? 0 : -1} draggable={it.files.length > 0} ondragstart={(e) => drag(e, it)} onclick={() => show(it.id)} data-output={it.id}>
                      <span class="pic">{#if it.thumb}<img src={thumbOf(it.thumb.startsWith('out/thumbnail_') && out?.files.some(f => f.path === chosenPath) ? chosenPath : it.thumb)} alt="" loading="lazy" />{:else}<Icon name={it.kind === 'video' ? 'film' : it.kind === 'choose' ? 'pencil' : it.kind === 'captions' || it.kind === 'words' ? 'note' : 'file'} size={14} />{/if}</span>
                      <span class="name">{it.label}</span>
                      <span class="size num">{itemSize(it)}</span>
                    </button>
                  </li>
                {/each}
              </ul>
            {/snippet}
            {#if group === 'Files'}
              <details bind:open={moreFiles}><summary class="label">For other programs</summary>{@render links()}</details>
            {:else}
              <p class="label">{group}</p>
              {@render links()}
            {/if}
          {/if}
        {/each}
        {#if !items.length && live}<p class="dim pad">Your video will appear here when it is ready.</p>{/if}
        {#if missingText.length}
          <section class="older" aria-label="Files in the output folder">
            <p class="dim">This version of <span class="mono">rushes serve</span> sends images and videos only. A finished run also writes these; open the folder to get them.</p>
            <ul class="names">{#each missingText as p (p)}<li class="mono">{fileName(p)}</li>{/each}</ul>
            <button class="btn sm" onclick={reveal}><Icon name="folder" size={14} />Open the output folder</button>
          </section>
        {/if}
      </div>
      {#if items.some(i => i.id === 'out/master.mp4')}
        <a class="btn ghost upload" href="https://studio.youtube.com/" target="_blank" rel="noopener noreferrer">Upload in YouTube Studio <Icon name="external" size={13} /></a>
      {/if}
      <div class="unmade"><ModelNotice run={s.run} status={s.status} live={!!s.active} {onrepeat} /></div>
      {#if qa}
        {#if qa.skills.length}
          <details class="checks">
            <summary>Editing skills by job</summary>
            <ul>{#each qa.skills as skill}<li>{skill}</li>{/each}</ul>
          </details>
        {/if}
        <details bind:this={checks} class="checks" class:bad={!qa.ok} bind:open={checksOpen}>
          <summary><Icon name={qa.ok ? 'check' : 'warn'} size={14} /><span>{passed} of {qa.gates.length} checks passed</span></summary>
          <ul>{#each qa.gates as [name, pass] (name)}<li class:failed={!pass}><Icon name={pass ? 'check' : 'x'} size={12} /><span class="mono">{name}</span>{#if !pass}<span class="sr-only">failed</span>{/if}</li>{/each}</ul>
        </details>
      {/if}
    </nav>

    <section class="pane" aria-label={current?.label ?? 'Preview'}>
      <header class="head">
        <h2>{current?.label ?? 'Export'}</h2>
        {#if file && !master}<span class="dim num">{bytes(file.size)}</span>{/if}
        <div class="sp"></div>
        {#if more.length}<ProjectMenu label="More for {file ? fileName(file.path) : 'this output'}" items={more} down />{/if}
        {#if naming && (master || current?.kind === 'words')}
          <span class="save" role="status">Reading title…</span>
        {:else if saveUrl}
          <a class="btn save" class:primary={!s.unbuilt && !live} bind:this={download} data-command="outputs.export" href={saveUrl} download={saveName} title="{saveName} ({exportKeys})">{saveLabel}</a>
        {/if}
      </header>

      {#if current?.kind === 'choose'}
        <ShortsChooser {s} {readOnly} {onbuild} />
      {:else if !current}
        <div class="stage empty"><p class="dim">{live ? 'Your video will appear here when it is ready.' : 'No output is selected.'}</p></div>
      {:else if current.kind === 'video' && videoUrl}
        {#key videoUrl}
          <Player bind:this={player} src={videoUrl} label={current.label} first bind:muted bind:duration command="outputs.play"
            onsize={(w, h) => { if (current) dims[file?.path ?? current.id] = { w, h }; }} />
        {/key}
        {#if master && !live && s.qa?.info?.storyboard_match}
          <p class="match">{matchLine(s.qa.info.storyboard_match)}</p>
        {/if}
        {#if shortBody}
          <div class="field owes"><span class="label">Description</span><p class="dim">This Short shows pictures whose terms ask for credit. Upload it with this text.</p><p class="pre">{shortBody}</p><button class="btn sm ghost copy" aria-label="Copy the description" onclick={copyShort}><Icon name="copy" size={12} />Copy</button></div>
        {/if}
      {:else if current.kind === 'thumbnails'}
        <div class="stage scrolls">
          {#if fields.thumbnail && chosen && fields.thumbnail !== chosen}
            <p class="dim">Thumbnail {fields.thumbnail} is missing from this video, so Export uses thumbnail {chosen}.</p>
          {/if}
          <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
          <ol class="grid3" onkeydown={stepThumb}>
            {#each current.files as f, i (f.path)}
              {@const line = gateLine(thumbInfo[f.path])}
              {@const look = thumbInfo[f.path]?.needs_a_look}
              <li>
                <button class="th" aria-pressed={sub === i} aria-label="Thumbnail {i + 1}{f.path === chosenPath ? ', in use' : ''}{look ? ', needs a look' : ''}" tabindex={sub === i ? 0 : -1} onclick={() => { sub = i; changing = null; if (shell.phone) peek = true; }} ondblclick={() => { sub = i; peek = true; }}>
                  <img src={thumbOf(f.path)} alt="" loading="lazy" onload={(e) => sized(e, f.path)} />
                  {#if f.path === chosenPath}<span class="chip best">In use</span>{/if}
                  {#if look}<span class="chip look"><Icon name="warn" size={12} />Needs a look</span>{/if}
                </button>
                <p class="cap"><span>Thumbnail {i + 1}</span>{#if line && !look}<span class="gate" class:bad={line.bad}>{line.text}</span>{/if}</p>
                {#if canChange}
                  {#each thumbInfo[f.path]?.needs_a_look_reasons ?? [] as why}<p class="hint">{why}</p>{/each}
                  <div class="choices">
                    <button class="btn sm" disabled={f.path === chosenPath} onclick={() => {
                      sub = i;
                      changing = null;
                      s.edits.saveField('thumbnail', Number(f.path.match(/thumbnail_(\d+)/)?.[1]));
                    }}>Use this</button>
                    <button class="btn sm ghost" onclick={() => changeThumbnail(i, 'text')}>Edit words</button>
                    <button class="btn sm ghost" onclick={() => changeThumbnail(i, 'frame')}>Another moment</button>
                  </div>
                  {#if sub === i && changing}
                    <form onsubmit={e => {
                      e.preventDefault();
                      if (changing === 'text') {
                        const at = i === 0 ? fields.frame ?? thumbInfo[f.path]?.source_t : thumbInfo[f.path]?.source_t;
                        s.edits.saveField('text', headline.trim(), at ?? undefined);
                      } else s.edits.saveField('frame', frame);
                      changing = null;
                    }}>
                      {#if changing === 'text'}
                        <label>Thumbnail words<input class="input" required maxlength="100" bind:value={headline} /></label>
                      {:else}
                        {#if source && app.caps.source_media}<img class="moment" alt="New moment" src={app.client.poster(take, source.file, frame)} />{/if}
                        <label>Moment in the recording (seconds)<input class="input" type="number" min="0" max={source?.duration ?? undefined} step="any" required bind:value={frame} /></label>
                      {/if}
                      <p class="hint">The next update puts this change on the first thumbnail.</p>
                      <button class="btn sm" disabled={changing === 'text' && !headline.trim()}>Use this</button>
                      <button type="button" class="btn sm ghost" onclick={() => (changing = null)}>Cancel</button>
                    </form>
                  {/if}
                {/if}
              </li>
            {/each}
          </ol>
          {#if fewer}<p class="hint" data-testid="thumbnail-summary">{fewer}</p>{/if}
          <p class="hint dim">{#if shell.phone}Tap a picture to enlarge it.{:else}<span class="kbd">Space</span> shows the selected picture at full size{/if}</p>
        </div>
      {:else if current.kind === 'image' && file}
        <div class="stage"><button class="single" aria-label="Peek: {current.label} at full size" onclick={() => (peek = true)}><img src={thumbOf(file.path)} alt={current.label === 'Contact sheet' ? 'Contact sheet: a frame every few seconds of the video' : current.label} onload={(e) => sized(e, file.path)} /></button></div>
      {:else if current.kind === 'words'}
        <div class="stage scrolls text">
          {#if naming}<Loading onretry={load} />
          {:else if missingDescription}
            <p class="dim">I couldn’t check the footage credits, so copying and saving the description are on hold.</p>
            <button class="btn sm" onclick={load}>Try again</button>
          {:else if title || body || canChange}
            <div class="field"><span class="label">Title</span>{#if canChange}<input class="input" aria-label="Title" maxlength="100" value={title}
              oninput={e => s.edits.type('title', e.currentTarget.value)} onblur={() => s.edits.flush()} />{:else}<p class="big">{title}</p>{/if}<button class="btn sm ghost copy" aria-label="Copy the title" onclick={() => copy(title, 'the title')}><Icon name="copy" size={12} />Copy</button></div>
            {#if body || canChange}<div class="field"><span class="label">Description</span>{#if canChange}<textarea class="input" aria-label="Description" rows="8" maxlength="5000" value={editable}
              oninput={e => s.edits.type('description', e.currentTarget.value)} onblur={() => s.edits.flush()}></textarea>
              {#if body !== editable}<p class="pre">{credits}</p>{/if}
              {:else}<p class="pre">{body}</p>{/if}<button class="btn sm ghost copy" aria-label="Copy the description" onclick={() => copy(body, 'the description')}><Icon name="copy" size={12} />Copy</button></div>{/if}
            {#if s.edits.saving}<p class="dim" role="status">{s.edits.saving}</p>{/if}
            {#if meta?.tags?.length}<div class="field"><span class="label">Tags</span><p class="tags">{#each meta.tags as tag (tag)}<span class="chip">{tag}</span>{/each}</p><button class="btn sm ghost copy" aria-label="Copy the tags" onclick={() => copy(meta.tags.join(', '), 'the tags')}><Icon name="copy" size={12} />Copy</button></div>{/if}
            {#if generated}<div class="field" data-testid="generated-media"><span class="label">Generated media</span><p>{generated}</p></div>{/if}
          {:else}
            <p class="dim">{out && !out.text ? 'This version of rushes serve cannot send text files yet.' : 'Written by the “Title and description” step.'}</p>
          {/if}
        </div>
      {:else if current.kind === 'captions'}
        <div class="stage scrolls text">
          {#if cues.length}
            <ol class="cues">{#each cues as c, i (i)}<li><span class="mono num">{c.at}</span><span>{c.text}</span></li>{/each}</ol>
          {:else}
            <p class="dim">{out && !out.text ? 'This version of rushes serve cannot send text files yet.' : 'The captions file is shown here once it can be read.'}</p>
          {/if}
          {@render formats(current)}
        </div>
      {:else if file}
        <div class="stage scrolls text">
          {#if texts[file.path] !== undefined}<pre class="mono raw">{texts[file.path]}</pre>
          {:else}<p class="dim">{file.kind === 'text' || file.kind === 'json' ? ((file.size ?? 0) > TEXT_LIMIT ? 'This file is too large to show here. Export it to read it.' : 'Reading the file.') : 'No preview for this kind of file. Export it, or reveal it in its folder.'}</p>{/if}
        </div>
      {/if}
    </section>
  </div>
{/if}

<!-- the files of a row that has several: the one chosen is the one Export, Copy path and Copy link act on -->
{#snippet formats(it: OutputItem)}
  {#if it.files.length > 1}
    <div class="formats"><span class="label">File</span>
      <div class="seg" role="radiogroup" aria-label="File">
        {#each it.files as f, i (f.path)}<button role="radio" aria-checked={sub === i} onclick={() => (sub = i)}>{fileName(f.path)}</button>{/each}
      </div>
    </div>
  {/if}
{/snippet}

{#if peek && pictures[sub]}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_click_events_have_key_events -->
  <div class="peek" role="dialog" aria-modal="true" aria-label="Peek: {current?.label}" tabindex="-1" onkeydown={peekKey} onclick={() => (peek = false)} {@attach (el) => (el as HTMLElement).focus()}>
    <img src={thumbOf(pictures[sub].path)} alt="{current?.label ?? 'Picture'} at full size" />
    <p class="peekbar"><span>{current?.label}</span>{#if pictures.length > 1}<span class="num">{sub + 1} of {pictures.length}</span>{/if}<span>{#if shell.phone}Tap to close{:else}<span class="kbd">Esc</span> closes{/if}</span></p>
  </div>
{/if}

<style>
  .fill { flex: 1; display: grid; place-items: center; }
  .outputs { flex: 1; min-height: 0; display: grid; grid-template-columns: 280px minmax(0, 1fr); }
  .dim { color: var(--c-muted); }
  .sp { flex: 1; }

  /* the list: 44 px rows with a picture and a size */
  .olist { display: flex; flex-direction: column; min-height: 0; border-right: 1px solid var(--c-line); container-type: inline-size; }
  .scroll { flex: 1; min-height: 0; overflow: auto; padding: var(--s-4); }
  .olist .label { margin: var(--s-5) var(--s-4) var(--s-2); }
  .olist summary { min-height: var(--h-sm); }
  .olist .label:first-child { margin-top: var(--s-2); }
  ul { list-style: none; margin: 0; padding: 0; }
  .orow { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-touch); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-text); text-align: left; }
  .orow:hover { background: var(--c-hover); }
  .orow[aria-current='true'] { background: var(--c-accent-soft); }
  .pic { flex: none; display: grid; place-items: center; width: 48px; height: 28px; overflow: hidden; border-radius: var(--r-xs); background: var(--c-raised); color: var(--c-faint); }
  .pic img { width: 100%; height: 100%; object-fit: cover; }
  .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  /* large text (the row is less than 16 letters wide): the name wraps and the row grows, nothing is cut */
  @container (max-width: 16em) { .name { overflow-wrap: anywhere; white-space: normal; } }
  .size { flex: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .pad { padding: var(--s-4); }
  .older { display: grid; gap: var(--s-4); margin: var(--s-6) var(--s-4) var(--s-4); font-size: var(--fs-sm); }
  .older .btn { justify-self: start; }
  .names li { color: var(--c-muted); }
  /* the checks: one line, which opens by itself when one failed */
  .checks { flex: none; max-height: 40%; overflow: auto; border-top: 1px solid var(--c-line); font-size: var(--fs-sm); }
  .checks summary { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-md); padding: 0 var(--s-6); color: var(--c-muted); list-style: none; }
  .checks summary:focus-visible { outline-offset: -2px; }
  .checks summary :global(svg) { color: var(--c-success); }
  .checks.bad summary { color: var(--c-danger); }
  .checks.bad summary :global(svg) { color: var(--c-danger); }
  .checks ul { padding: 0 var(--s-6) var(--s-4); display: grid; gap: var(--s-2); }
  .checks li { display: flex; align-items: center; gap: var(--s-3); min-width: 0; color: var(--c-muted); }
  .checks li span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .checks li.failed { color: var(--c-danger); }

  /* the preview: a head with the actions, then the stage */
  .pane { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .match { padding: var(--s-4) var(--s-6); color: var(--c-muted); font-size: var(--fs-sm); }
  .head { flex: none; display: flex; align-items: center; gap: var(--s-4); height: var(--w-toolbar); padding: 0 var(--s-5) 0 var(--s-6); border-bottom: 1px solid var(--c-line); }
  .head h2 { min-width: 0; font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); overflow-wrap: anywhere; }
  .head .dim { flex: none; font-size: var(--fs-sm); }
  .head :global(.pm) { margin-left: 0; }
  .save, .upload { flex: none; text-decoration: none; }
  .upload { margin: var(--s-4); }
  .choices { display: flex; flex-wrap: wrap; gap: var(--s-2); margin-top: var(--s-3); }
  .moment { width: 100%; }
  form, form .input { margin-top: var(--s-3); }
  .input { width: 100%; min-width: 0; }
  textarea.input { height: auto; resize: vertical; }
  .stage { position: relative; flex: 1; min-height: 0; display: grid; place-items: center; background: var(--c-bg); }

  /* place-items also centres the children of a block box: back to normal for the panes that scroll */
  .stage.scrolls { display: block; place-items: normal; overflow: auto; padding: var(--s-8); }
  .stage.text { background: var(--c-surface); }
  .stage.empty { background: var(--c-surface); }

  /* thumbnails: three across, the result of the checks as a line under each */
  .unmade:not(:empty) { padding: 0 var(--s-5) var(--s-4) var(--s-6); }
  .grid3 { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-6); }
  .th { position: relative; display: block; width: 100%; padding: 0; border: 0; border-radius: var(--r-md); overflow: hidden; background: var(--c-raised); outline: 2px solid transparent; outline-offset: 2px; }
  .th[aria-pressed='true'] { outline-color: var(--c-text); }
  .th img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; }
  .best { position: absolute; top: var(--s-4); left: var(--s-4); background: var(--c-media-scrim); color: var(--c-on-media); }
  .cap { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s-4); margin-top: var(--s-4); font-size: var(--fs-sm); }
  .look { position: absolute; bottom: var(--s-4); left: var(--s-4); background: var(--c-media-scrim); color: var(--c-warning); }
  .gate { color: var(--c-muted); font-size: var(--fs-sm); }
  .gate.bad { color: var(--c-danger); }
  .hint { margin-top: var(--s-8); font-size: var(--fs-sm); }
  .single { max-width: 100%; max-height: 100%; padding: 0; border: 0; background: transparent; cursor: zoom-in; }
  .single img { display: block; max-width: 100%; max-height: calc(100dvh - 180px); object-fit: contain; }

  /* the words: text to read, each part with a Copy that shows when it is pointed at */
  .text > * { max-width: 720px; }
  .field { position: relative; padding: var(--s-4) 72px var(--s-4) 0; }
  .field + .field { border-top: 1px solid var(--c-line); }
  .field.owes { flex: none; max-height: 34%; overflow: auto; padding: var(--s-6) 88px var(--s-6) var(--s-6); border-top: 1px solid var(--c-line); font-size: var(--fs-sm); }
  .field p { margin-top: var(--s-2); overflow-wrap: anywhere; }
  .big { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: 550; }
  .pre { color: var(--c-muted); white-space: pre-wrap; }
  .tags { display: flex; flex-wrap: wrap; gap: var(--s-2); }
  .copy { position: absolute; top: var(--s-4); right: 0; opacity: 0; }
  .field:hover .copy, .field:focus-within .copy { opacity: 1; }
  .formats { display: flex; align-items: center; gap: var(--s-5); margin-top: var(--s-8); }
  .cues { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--s-2); }
  .cues li { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: var(--s-5); }
  .cues .mono { color: var(--c-faint); font-size: var(--fs-sm); }
  .raw { margin: 0; max-width: none; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); white-space: pre-wrap; overflow-wrap: anywhere; }

  /* the inspector's Item tab */
  .about { padding: var(--s-6); }
  .about h3 { font-size: var(--fs-lg); line-height: var(--lh-lg); }
  dl { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: var(--s-3) var(--s-5); margin: var(--s-6) 0 0; font-size: var(--fs-sm); }
  dt { color: var(--c-muted); }
  dd { margin: 0; overflow-wrap: anywhere; }
  .path { color: var(--c-muted); }
  .about .gate { margin-top: var(--s-6); }
  .about .dim { margin-top: var(--s-4); font-size: var(--fs-sm); }

  /* Peek: the picture alone, over everything */
  .peek { position: fixed; z-index: 80; inset: 0; display: grid; place-items: center; padding: var(--s-9) var(--s-9) var(--s-11); background: var(--c-smoke); outline: none; cursor: zoom-out; }
  .peek img { width: 100%; height: 100%; min-width: 0; min-height: 0; object-fit: contain; }
  .peekbar { position: absolute; left: 50%; bottom: var(--s-7); translate: -50% 0; display: flex; align-items: center; gap: var(--s-6); padding: var(--s-2) var(--s-5); border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); white-space: nowrap; }

  @media (pointer: coarse) {
    .copy { opacity: 1; }
    .orow { margin-bottom: var(--s-4); }
    .checks summary { min-height: var(--h-touch); }
    .head { height: auto; min-height: var(--w-toolbar); padding-top: var(--s-2); padding-bottom: var(--s-2); }
    .head :global(.pm) { margin-right: var(--s-4); }
    .formats .seg { flex-wrap: wrap; }
    .grid3 { gap: var(--s-6); }
  }
  @media (max-width: 1099px) {
    .outputs { display: flex; flex-direction: column; }
    /* what is selected comes first, then the files; Tab follows the eye where the browser can */
    .outputs { reading-flow: flex-visual; }
    .olist { order: 1; flex: none; border-top: 1px solid var(--c-line); border-right: 0; }
    .scroll { flex: none; overflow: visible; }
    .checks { max-height: none; }
    .pane { flex: none; }
    .stage { min-height: 240px; }
    /* never so tall that the first files are below the screen */
    .pane :global(.player .stage) { width: 100%; aspect-ratio: 16 / 9; min-height: 0; max-height: 52dvh; }
    .stage.scrolls { overflow: visible; padding: var(--s-6); }
  }
  @media (max-width: 600px) {
    .grid3 { grid-template-columns: 1fr; }
    .head { height: auto; padding: var(--s-2) var(--s-4); gap: var(--s-2); }
    .head h2 { flex: auto; }
    .save { flex: none; }
    .choices .btn, .save { min-height: 44px; }
    .head .dim { display: none; }
    .peek { padding: var(--s-6) var(--s-4) var(--s-10); }
  }
</style>
