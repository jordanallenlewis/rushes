<script lang="ts">
  import ProductLogo from '../components/ProductLogo.svelte';
  // Everything the run made, in one place (#29). A list on the left (the videos, what goes with the upload, every
  // other file); the selected row is shown beside it: a video in the same transport as Review, the thumbnails as a
  // grid with Peek, the words as text you can copy. "Export…" saves; the row can be dragged out of the window.
  // A run still going shows what exists so far and keeps looking.
  import { msg } from '../lib/locale';
  import { onMount, tick, untrack } from 'svelte';
  import { checkLine, reportChecks } from '../lib/checks';
  import { app } from '../lib/app.svelte';
  import { notices } from '../lib/notices.svelte';
  import { plainError } from '../lib/plainError';
  import { commands } from '../lib/commands.svelte';
  import { dragOut, nativeShell } from '../lib/platform';
  import { shell } from '../lib/shell.svelte';
  import type { Session } from '../lib/session.svelte';
  import type { TakeRuns } from '../lib/takeRuns.svelte';
  import { jobSkills, type JobAttempt, bytes, diskPath, EDITORS, type Editor, exportTimeline, exportChoices, fileName, fileUrl, gateLine, generatedNote, thumbnailInfo, thumbnailSummary, itemSize, KNOWN_TEXT, loadOutputs, outputItems, shareLink, shortText, srtCues, type ExportChoice, type ItemGroup, type Loaded, type OutputFile, type OutputItem, folderName } from '../lib/outputs';
  import { fmtTime } from '../lib/runModel';
  import { openRequest, outputTarget } from '../lib/openRequest.svelte';
  import { popIn, popOut, reducedMotion } from '../lib/motion';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import ModelNotice from '../components/ModelNotice.svelte';
  import ProjectMenu from '../components/ProjectMenu.svelte';
  import FirstPicture from '../components/FirstPicture.svelte';
  import ShortsChooser from '../components/ShortsChooser.svelte';
  import Transport from '../components/Transport.svelte';

  let { s, runs, onrepeat, onbuild, readOnly = false }: { s: Session; runs: TakeRuns; onrepeat?: () => void; onbuild?: () => Promise<void>; readOnly?: boolean } = $props();
  const take = $derived(s.take);
  const profile = $derived(s.profile);

  let out = $state<Loaded | null>(null);
  let failed = $state(false);
  let texts = $state<Record<string, string>>({});
  let qa = $state<ReturnType<typeof reportChecks>>(); // undefined while loading, null without a current report
  let skills = $state<string[]>([]);

  const TEXT_LIMIT = 256 * 1024; // a text file up to this size is shown; a larger one is named
  const wanted = (f: OutputFile) => /(description\.txt|meta\.json|thumbnails\.json|captions\.srt|short_\d+\.txt)$/.test(f.path);
  let listing = 0;
  async function read(f: OutputFile, turn = listing, listingData = out, target = texts) {
    if (f.path in target || !listingData?.text) return;
    if (/short_\d+\.txt$/.test(f.path)) {
      const video = listingData.files.find((v) => v.kind === 'video' && shortText(v.path) === f.path);
      if (!video || (f.mtime != null && video.mtime != null && f.mtime < video.mtime)) return;
    }
    try {
      const r = await fetch(fileUrl(app.client, take, profile, f.path, false), { cache: 'no-store' });
      if (!r.ok) return;
      const text = await r.text();
      if (turn === listing) target[f.path] = text;
    } catch {
      /* shown as a plain file */
    }
  }
  async function load() {
    const turn = ++listing;
    qa = undefined;
    skills = [];
    try {
      const latest = await loadOutputs(app.client, take, profile);
      if (turn !== listing) return;
      // Know the ranking before resolving a file selection or a link into this gallery.
      const scores = latest.text && latest.files.find(f => f.path === 'out/thumbnails.json');
      const initial: Record<string, string> = {};
      if (scores) await read(scores, turn, latest, initial);
      if (turn !== listing) return;
      texts = initial;
      out = latest;
      failed = false;
    } catch (e) {
      if (turn !== listing) return;
      texts = {};
      failed = true;
      app.error(e, 'Could not list the outputs');
      return;
    }
    for (const f of out.files) {
      if (turn !== listing) return;
      if (wanted(f) && f.path !== 'out/thumbnails.json') await read(f, turn);
    }
    try {
      const q = await app.client.qa(take, profile);
      if (turn !== listing) return;
      skills = jobSkills(q.ai_jobs as JobAttempt[] | undefined);
      qa = hasMaster && !live && runs.row(profile)?.checks !== null ? reportChecks(q) : null;
    } catch {
      if (turn === listing) qa = null;
    }
  }

  // ---- the list and what is selected in it
  const draftOk = $derived(!!runs.row(profile)?.draft && app.caps.draft);
  const thumbInfo = $derived(thumbnailInfo(texts['out/thumbnails.json']));
  const items = $derived(outputItems(out?.files ?? [], draftOk, app.caps.shorts, thumbInfo));
  const GROUPS: ItemGroup[] = ['Video', 'Package', 'Files'];
  let pick = $state<string | null>(null);
  let sub = $state(0); // which file of a row with several: the thumbnail, the caption format, the words file
  const current = $derived(items.find((i) => i.id === pick) ?? items[0] ?? null);
  const file = $derived(current?.files[Math.min(sub, Math.max(0, current.files.length - 1))] ?? null);
  const live = $derived(!!(out?.running || s.active));
  const missingText = $derived(out && !out.text ? KNOWN_TEXT : []);
  const hasMaster = $derived(items.some(it => it.id === 'out/master.mp4'));
  const verdict = $derived(qa ? checkLine(qa.counts) : 'Checks needed');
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
    if (id !== current?.id) sub = 0;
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
  let video = $state<HTMLVideoElement | null>(null);
  let playing = $state(false); let t = $state(0); let duration = $state(0); let muted = $state(false);
  // picture sizes, read from each picture or video as it loads
  let dims = $state<Record<string, { w: number; h: number }>>({});
  const natural = $derived(dims[file?.path ?? current?.id ?? ''] ?? null);
  const sized = (e: Event, key: string) => { const el = e.currentTarget as HTMLImageElement; dims[key] = { w: el.naturalWidth, h: el.naturalHeight }; };
  const videoUrl = $derived(
    current?.kind !== 'video' ? null : current.id === 'out/master.mp4' ? s.masterUrl : current.id === 'draft' ? app.client.media(take, profile, 'draft') : fileUrl(app.client, take, profile, current.id),
  );
  $effect(() => { void videoUrl; playing = false; t = 0; duration = 0; untouched = true; });
  // until somebody plays or moves, a video that fades up from black shows its first frame that can be seen
  let untouched = $state(true);
  $effect(() => { if (playing || t > 0) untouched = false; });
  function toggle() { if (!video) return; if (video.paused) video.play().catch(() => undefined); else video.pause(); }
  function seek(x: number) { if (video) { video.currentTime = x; t = x; } }

  // ---- the words
  const meta = $derived.by(() => {
    try {
      if (!texts['out/meta.json']) return null;
      const raw = JSON.parse(texts['out/meta.json']) as { title?: string; description?: string; tags?: string[]; snippet?: { title?: string; description?: string; tags?: string[] } };
      return { title: raw.title ?? raw.snippet?.title, description: raw.description ?? raw.snippet?.description, tags: raw.tags ?? raw.snippet?.tags ?? [] };
    } catch {
      return null;
    }
  });
  const desc = $derived(texts['out/description.txt'] ?? '');
  const title = $derived(meta?.title ?? desc.split('\n')[0] ?? '');
  const body = $derived(meta?.description ?? desc.split('\n').slice(2).join('\n').trim());
  /** A Short that shows pictures of others has a text of its own, with their credit: title, empty line, description. */
  const shortBody = $derived(current?.kind === 'video' ? (texts[shortText(current.id)] ?? '').split('\n').slice(2).join('\n').trim() : '');
  const generated = $derived(generatedNote(texts['out/meta.json']));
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
  async function reveal(project = take, style = profile, selected = file, folder = outdir) {
    try {
      if (nativeShell?.reveal && selected && folder) return await nativeShell.reveal(diskPath(folder, selected.path));
      const r = await app.client.openFolder(project, style, 'out');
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

  // ---- Quick Export: a menu of what can be saved from this row
  let exporting = $state(false); let exportButton = $state<HTMLButtonElement | null>(null); let exportMenu = $state<HTMLElement | null>(null);
  const choices = $derived(current ? exportChoices(current, out?.files ?? []).filter((c) => !c.files.length || c.files.every(canServe)) : []);
  async function openExport() {
    if (!choices.length) return;
    exporting = true;
    await tick();
    exportMenu?.querySelector<HTMLElement>('[role="menuitem"]:not([aria-disabled="true"])')?.focus();
  }
  function closeExport(focus = true) { exporting = false; if (focus) exportButton?.focus(); }
  function download(project: string, style: string, path: string) {
    const a = document.createElement('a');
    a.href = fileUrl(app.client, project, style, path, true);
    a.download = fileName(path);
    document.body.append(a);
    a.click();
    a.remove();
  }
  function save(c: ExportChoice) {
    closeExport();
    // one saved file per click of a link the page makes: several are spaced so the browser takes each
    c.files.forEach((f, i) => setTimeout(download, i * 400, take, profile, f.path));
    // The listing confirms the file in the project. A browser controls the separate download.
    const [saved] = c.files;
    if (c.files.length === 1 && saved.path === 'out/master.mp4') {
      const project = take, style = profile, folder = outdir;
      const canShow = app.caps.open_folder || (nativeShell?.reveal && folder);
      notices.post({
        key: `master:${project}/${style}`, weight: 'card', tone: 'ok', title: msg('export.saved'),
        text: msg('export.location', { project }),
        main: canShow ? { label: msg('export.reveal'), run: () => void reveal(project, style, saved, folder) } : undefined,
      });
    } else {
      app.toast('ok', c.files.length === 1 ? msg('export.file', { file: fileName(saved.path) }) : msg('export.files', { count: c.files.length }));
    }
  }
  const canFinish = $derived(app.caps.nle_export && !readOnly && (current?.id === 'out/master.mp4' || !out?.files.some(f => f.path === 'out/master.mp4')));
  const packing = $derived(notices.list.some(n => n.key?.startsWith('timeline:') && n.weight === 'progress'));
  async function finish({ format, label }: Editor) {
    if (live || packing) return;
    closeExport();
    const project = take, style = profile, folder = outdir;
    const key = `timeline:${project}/${style}/${format}`;
    const progress = (done: number, total: number) => notices.post({
      key, weight: 'progress', title: `Exporting for ${label}`, text: project,
      progress: { done, total, text: total ? `${done} of ${total} files` : 'Preparing the timeline…' },
    });
    progress(0, 0);
    try {
      const { path, missing } = await exportTimeline(app.client, project, style, format, progress);
      const reveal = nativeShell?.reveal;
      notices.post({
        key, weight: 'card', tone: 'ok', title: `${label} timeline ready`,
        text: `${project} · ${fileName(path)}` + (missing ? `. Relink ${missing} missing media file${missing === 1 ? '' : 's'} in the editor.` : ''),
        main: reveal && folder ? { label: msg('export.reveal'), run: () => reveal(diskPath(folder, path)) }
          : { label: 'Download ZIP', run: () => download(project, style, path) },
      });
      if (project === take && style === profile) void load();
    } catch (e) {
      notices.post({ key, weight: 'card', tone: 'error', title: `Could not export for ${label}`, ...plainError(e) });
    }
  }
  function exportKey(e: KeyboardEvent) {
    const all = [...(exportMenu?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([aria-disabled="true"])') ?? [])];
    const at = all.indexOf(document.activeElement as HTMLElement);
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeExport(); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); all[(at + (e.key === 'ArrowDown' ? 1 : -1) + all.length) % all.length]?.focus(); }
  }

  // ---- Peek: the selected thumbnail (or picture) at full size
  let making = $state(false);
  async function makeAnother() {
    if (making || live || readOnly) return;
    making = true;
    try {
      await app.client.rerun(take, profile, 'thumbnails');
      app.toast('ok', msg('thumb.making'));
      await s.refreshRun();
      await load();
    } catch (error) {
      app.error(error, msg('thumb.retryError'));
    } finally {
      making = false;
    }
  }
  let peek = $state(false);
  const pictures = $derived(current?.kind === 'thumbnails' || current?.kind === 'image' ? current.files : []);
  const canPeek = $derived(!!pictures[sub] && !gateLine(thumbInfo[pictures[sub].path])?.bad);
  function peekKey(e: KeyboardEvent) {
    if (e.key === 'Escape' || e.key === ' ' || e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); peek = false; }
    else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      // Browsing the good pictures must not reveal a rejected one along the way.
      for (let i = 1; i < pictures.length; i++) {
        const next = (sub + (e.key === 'ArrowRight' ? i : -i) + pictures.length) % pictures.length;
        if (!gateLine(thumbInfo[pictures[next].path])?.bad) { sub = next; break; }
      }
    }
  }
  function stepThumb(e: KeyboardEvent) {
    // Leave Space on the retry and view buttons to the button itself.
    if (e.key === ' ' && (e.target as HTMLElement).closest('.rejected, .view')) e.stopPropagation();
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    sub = (sub + (e.key === 'ArrowRight' ? 1 : -1) + pictures.length) % pictures.length;
    void tick().then(() => document.querySelector<HTMLElement>('.grid3 [aria-pressed="true"]')?.focus());
  }

  // A short re-run can start and finish between polls, including a re-check of the same video.
  const revision = $derived(JSON.stringify([s.masterUrl, s.run?.run, s.run?.ended, !!s.active, runs.row(profile)?.checks]));
  $effect(() => { void revision; untrack(() => void load()); });
  onMount(() => {
    shell.slots = { item };
    // A run still going: look again every few seconds; a finished one is read once.
    const timer = setInterval(() => {
      if (out?.running || s.active) void load();
    }, 4000);
    const off = commands.register([
      { id: 'outputs.export', title: 'Export the selected output…', group: 'Outputs', keys: 'Mod+E', icon: 'down', hint: 'Export', aliases: ['save', 'download', 'quick export'], when: () => choices.length > 0, run: () => void openExport() },
      { id: 'outputs.reveal', title: 'Reveal the selected output in its folder', group: 'Outputs', keys: 'Mod+Shift+R', icon: 'folder', aliases: ['open folder', 'finder', 'explorer'], when: () => !!file && (app.caps.open_folder || !!nativeShell?.reveal), run: () => void reveal() },
      { id: 'outputs.copy-path', title: 'Copy the path of the selected output', group: 'Outputs', keys: 'Mod+Shift+C', icon: 'copy', when: () => !!file, run: () => void copyPath() },
      { id: 'outputs.copy-link', title: 'Copy a link to the selected output', group: 'Outputs', icon: 'link', when: () => !!file && canServe(file), run: () => void copyLink() },
      { id: 'outputs.play', title: 'Play or pause', group: 'Outputs', keys: 'Space / K', icon: 'play', hint: 'Play', when: () => current?.kind === 'video' && !exporting, run: () => toggle() },
      { id: 'outputs.peek', title: 'Peek: the selected picture at full size', group: 'Outputs', keys: 'Space', icon: 'eye', hint: 'Peek', when: () => canPeek && !peek && !exporting, run: () => (peek = true) },
    ]);
    return () => { clearInterval(timer); off(); shell.slots = {}; };
  });
  const exportKeys = $derived(commands.shown('outputs.export', 'Mod+E'));
</script>

<svelte:window onpointerdown={(e) => { if (exporting && !(e.target as Element).closest('.export')) closeExport(false); }} />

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
          {#each thumbInfo[file.path]?.needs_a_look_reasons ?? [] as why (why)}<p class="hint">{why}</p>{/each}
        {/if}
      {:else if current.kind === 'choose'}
        <p class="dim">Each Short runs from its first to its last sentence in the finished video.</p>
      {:else}
        <p class="dim">The draft render of this run. It is replaced by the master when the run finishes.</p>
      {/if}
      {#if current.id === 'out/master.mp4' && !live && qa !== undefined}<p class="gate" class:bad={!!qa?.counts.failed}>{verdict}</p>{/if}
    {:else}
      <p class="dim">Select an output to see what it is.</p>
    {/if}
  </div>
{/snippet}

{#if failed && !out}
  <div class="fill">
    <EmptyState icon="warn" title="Could not list what this run made">
      <button class="btn" onclick={load}>Try again</button>
    </EmptyState>
  </div>
{:else if out && !out.files.length && !live}
  <div class="fill">
    <EmptyState icon="film" title="Nothing made yet">
      <p>Run the edit first. The master, thumbnails, Shorts and captions will appear here for export.</p>
    </EmptyState>
  </div>
{:else}
  <div class="outputs" aria-busy={!out}>
    <nav class="olist" aria-label="Outputs">
      {#if live}<p class="live"><i></i>Still running: showing what exists so far</p>{/if}
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div class="scroll" onkeydown={listKey}>
        {#each GROUPS as group (group)}
          {@const rows = items.filter((i) => i.group === group)}
          {#if rows.length}
            <p class="label">{group}</p>
            <ul>
              {#each rows as it (it.id)}
                <li>
                  <button class="orow" aria-current={current?.id === it.id ? 'true' : undefined} tabindex={current?.id === it.id ? 0 : -1} draggable={it.files.length > 0} ondragstart={(e) => drag(e, it)} onclick={() => show(it.id)} data-output={it.id}>
                    <span class="pic">{#if it.thumb}<img src={thumbOf(it.thumb)} alt="" loading="lazy" />{:else}<Icon name={it.kind === 'video' ? 'film' : it.kind === 'choose' ? 'pencil' : it.kind === 'captions' || it.kind === 'words' ? 'note' : 'folder'} size={14} />{/if}</span>
                    <span class="name">{it.label}</span>
                    <span class="size num">{itemSize(it)}</span>
                  </button>
                </li>
              {/each}
            </ul>
          {/if}
        {/each}
        {#if fewer && !items.some((i) => i.kind === 'thumbnails')}
          <p class="dim pad" data-testid="thumbnail-summary">{fewer}</p>
        {/if}
        {#if !items.length && live}<p class="dim pad">The master appears here when the render writes it.</p>{/if}
        {#if missingText.length}
          <section class="older" aria-label="Files in the output folder">
            <p class="dim">This version of <span class="mono">rushes serve</span> sends images and videos only. A finished run also writes these; open the folder to get them.</p>
            <ul class="names">{#each missingText as p (p)}<li class="mono">{fileName(p)}</li>{/each}</ul>
            <button class="btn sm" onclick={() => reveal()}><Icon name="folder" size={14} />Open the output folder</button>
          </section>
        {/if}
      </div>
      <div class="unmade"><ModelNotice run={s.run} status={s.status} live={!!s.active} {onrepeat} /></div>
      {#if skills.length}
        <details class="checks">
          <summary>Editing skills by job</summary>
          <ul>{#each skills as skill}<li>{skill}</li>{/each}</ul>
        </details>
      {/if}
      {#if qa && !live}
        <details class="checks" class:bad={!!qa.counts.failed} class:warned={!!qa.counts.warned} open={!!qa.counts.failed}>
          <summary><Icon name={qa.counts.failed || qa.counts.warned ? 'warn' : 'check'} size={14} /><span>{verdict}</span></summary>
          <ul>{#each qa.rows as { name, result } (name)}
            <li class={result}><Icon name={result === 'passed' ? 'check' : result === 'warned' ? 'warn' : 'x'} size={12} /><span class="mono">{name}</span>{#if result !== 'passed'}<span>{result === 'warned' ? 'warning' : 'failed'}</span>{/if}</li>
          {/each}</ul>
        </details>
      {:else if hasMaster && !live && qa === null}
        <p class="dim pad">{verdict}</p>
      {/if}
    </nav>

    <section class="pane" aria-label={current?.label ?? 'Preview'}>
      <header class="head">
        <h1 class="sr-only">Outputs</h1><h2>{current?.label ?? 'Outputs'}</h2>
        {#if file}<span class="fname mono">{fileName(file.path)}</span><span class="dim num">{bytes(file.size)}</span>{/if}
        <div class="sp"></div>
        {#if more.length}<ProjectMenu label="More for {file ? fileName(file.path) : 'this output'}" items={more} down />{/if}
        {#if choices.length}
          <div class="export">
            <button class="btn primary" bind:this={exportButton} data-command="outputs.export" aria-haspopup="menu" aria-expanded={exporting} title="Export ({exportKeys})" onclick={() => (exporting ? closeExport() : void openExport())}>Export…</button>
            {#if exporting}
              <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
              <div class="menu-list emenu popover" role="menu" aria-label="Quick export" tabindex="-1" bind:this={exportMenu} onkeydown={exportKey} in:popIn out:popOut>
                {#each choices as c (c.id)}
                  <button role="menuitem" aria-disabled={!c.files.length ? 'true' : undefined} onclick={() => { if (c.files.length) save(c); }}>
                    <span class="what">{c.label}</span><span class="detail">{c.detail}</span>
                  </button>
                {/each}
                {#if canFinish}
                  <div role="group" aria-label="Finish in another editor">
                    <p class="editors">Finish in another editor</p>
                    {#each EDITORS as editor (editor.format)}
                      <button role="menuitem" aria-disabled={live || packing ? 'true' : undefined} onclick={() => finish(editor)}>
                        <span class="what"><ProductLogo id={editor.format} />{editor.label}</span><span class="detail">{live ? 'Wait for the edit' : packing ? 'Export in progress' : 'ZIP'}</span>
                      </button>
                    {/each}
                  </div>
                {/if}
              </div>
            {/if}
          </div>
        {/if}
      </header>

      {#if current?.kind === 'choose'}
        <ShortsChooser {s} {readOnly} {onbuild} />
      {:else if !current}
        <div class="stage empty"><p class="dim">{live ? 'The master appears here when the render writes it.' : 'No output is selected.'}</p></div>
      {:else if current.kind === 'video' && videoUrl}
        <div class="stage">
          {#key videoUrl}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video bind:this={video} src={videoUrl} playsinline preload="metadata" aria-label={current.label} {muted}
              onclick={toggle} onplay={() => (playing = true)} onpause={() => (playing = false)} ontimeupdate={() => (t = video?.currentTime ?? 0)}
              onloadedmetadata={() => { duration = video?.duration ?? 0; if (video && current) dims[file?.path ?? current.id] = { w: video.videoWidth, h: video.videoHeight }; }}></video>
            <FirstPicture src={videoUrl} shown={untouched} />
          {/key}
        </div>
        <Transport {playing} time={t} {duration} command="outputs.play" ontoggle={toggle} onseek={seek}>
          <button class="btn icon ghost" aria-label={muted ? 'Turn the sound on' : 'Turn the sound off'} aria-pressed={muted} onclick={() => (muted = !muted)}><Icon name={muted ? 'sound-off' : 'sound'} /></button>
          <button class="btn icon ghost" aria-label="Full screen" onclick={() => void video?.requestFullscreen?.()}><Icon name="expand" /></button>
        </Transport>
        {#if shortBody}
          <div class="field owes"><span class="label">Description</span><p class="dim">This Short shows pictures whose terms ask for credit. Upload it with this text.</p><p class="pre">{shortBody}</p><button class="btn sm ghost copy" aria-label="Copy the description" onclick={copyShort}><Icon name="copy" size={12} />Copy</button></div>
        {/if}
      {:else if current.kind === 'thumbnails'}
        <div class="stage scrolls">
          <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
          <ol class="grid3" onkeydown={stepThumb}>
            {#each current.files as f, i (f.path)}
              {@const line = gateLine(thumbInfo[f.path])}
              {@const best = i === 0 && line?.bad === false}
              {@const number = f.path.match(/thumbnail_(\d+)/)?.[1] ?? i + 1}
              <li>
                {#if line?.bad}
                  <div class="th rejected" class:selected={sub === i}>
                    <span class="gate bad">{line.text}</span>
                    {#if !readOnly}
                      <button class="btn sm" disabled={making || live} title={msg('thumb.retry')} onclick={makeAnother}><Icon name="rerun" size={12} />{msg('thumb.again')}</button>
                    {/if}
                  </div>
                  <div class="cap">
                    <span>{msg('thumb.number', { number })}</span>
                    <button class="view" aria-label={msg('thumb.viewLabel', { number, reason: line.text })} aria-pressed={sub === i} onclick={() => { sub = i; peek = true; }}>{msg('thumb.view')}</button>
                  </div>
                {:else}
                  <button class="th" aria-pressed={sub === i} aria-label={msg(best ? 'thumb.top' : 'thumb.number', { number })} tabindex={sub === i ? 0 : -1} onclick={() => (sub = i)} ondblclick={() => { sub = i; peek = true; }}>
                    <img src={thumbOf(f.path)} alt="" loading="lazy" onload={(e) => sized(e, f.path)} />
                  </button>
                  <p class="cap"><span>{msg('thumb.number', { number })}</span>{#if best}<strong class="best"><Icon name="check" size={12} />{msg('thumb.best')}</strong>{:else if line}<span class="gate">{line.text}</span>{/if}</p>
                {/if}
              </li>
            {/each}
          </ol>
          {#if fewer}<p class="hint" data-testid="thumbnail-summary">{fewer}</p>{/if}
          {#if canPeek}<p class="hint dim"><span class="kbd">Space</span> shows the selected picture at full size</p>{/if}
        </div>
      {:else if current.kind === 'image' && file}
        <div class="stage"><button class="single" aria-label="Peek: {current.label} at full size" onclick={() => (peek = true)}><img src={thumbOf(file.path)} alt={current.label === 'Contact sheet' ? 'Contact sheet: a frame every few seconds of the master' : current.label} onload={(e) => sized(e, file.path)} /></button></div>
      {:else if current.kind === 'words'}
        <div class="stage scrolls text">
          {#if title || body}
            <div class="field"><span class="label">Title</span><p class="big">{title}</p><button class="btn sm ghost copy" aria-label="Copy the title" onclick={() => copy(title, 'the title')}><Icon name="copy" size={12} />Copy</button></div>
            {#if body}<div class="field"><span class="label">Description</span><p class="pre">{body}</p><button class="btn sm ghost copy" aria-label="Copy the description" onclick={() => copy(body, 'the description')}><Icon name="copy" size={12} />Copy</button></div>{/if}
            {#if meta?.tags?.length}<div class="field"><span class="label">Tags</span><p class="tags">{#each meta.tags as tag (tag)}<span class="chip">{tag}</span>{/each}</p><button class="btn sm ghost copy" aria-label="Copy the tags" onclick={() => copy(meta.tags.join(', '), 'the tags')}><Icon name="copy" size={12} />Copy</button></div>{/if}
            {#if generated}<div class="field" data-testid="generated-media"><span class="label">Generated media</span><p>{generated}</p></div>{/if}
          {:else}
            <p class="dim">{out && !out.text ? 'This version of rushes serve cannot send text files yet.' : 'Written by the “Title and description” step.'}</p>
          {/if}
          {@render formats(current)}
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
  <div class="peek" role="dialog" aria-modal="true" aria-label="Peek: {fileName(pictures[sub].path)}" tabindex="-1" onkeydown={peekKey} onclick={() => (peek = false)} {@attach (el) => (el as HTMLElement).focus()}>
    <img src={thumbOf(pictures[sub].path)} alt="{current?.label ?? 'Picture'} at full size" />
    <p class="peekbar"><span class="mono">{fileName(pictures[sub].path)}</span>{#if pictures.length > 1}<span class="num">{sub + 1} of {pictures.length}</span>{/if}<span><span class="kbd">Esc</span> closes</span></p>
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
  .live { display: flex; align-items: center; gap: var(--s-3); margin: 0; padding: var(--s-4) var(--s-6); border-bottom: 1px solid var(--c-line); color: var(--c-muted); font-size: var(--fs-sm); }
  .live i { flex: none; width: 6px; height: 6px; border-radius: 50%; background: var(--c-text); animation: pulse 1.2s var(--ease) infinite; }
  .pad { padding: var(--s-4); }
  .older { display: grid; gap: var(--s-4); margin: var(--s-6) var(--s-4) var(--s-4); font-size: var(--fs-sm); }
  .older .btn { justify-self: start; }
  .names li { color: var(--c-muted); }
  /* the checks: one line, which opens by itself when one failed */
  .checks { flex: none; max-height: 40%; overflow: auto; border-top: 1px solid var(--c-line); font-size: var(--fs-sm); }
  .checks summary { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-md); padding: 0 var(--s-6); color: var(--c-muted); list-style: none; }
  .checks summary::-webkit-details-marker { display: none; }
  .checks summary:focus-visible { outline-offset: -2px; }
  .checks summary :global(svg) { color: var(--c-success); }
  .checks.warned summary :global(svg), .checks li.warned { color: var(--c-warning); }
  .checks.bad summary { color: var(--c-danger); }
  .checks.bad summary :global(svg) { color: var(--c-danger); }
  .checks ul { padding: 0 var(--s-6) var(--s-4); display: grid; gap: var(--s-2); }
  .checks li { display: flex; align-items: center; gap: var(--s-3); min-width: 0; color: var(--c-muted); }
  .checks li span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .checks li.failed { color: var(--c-danger); }

  /* the preview: a head with the actions, then the stage */
  .pane { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .head { flex: none; display: flex; align-items: center; gap: var(--s-4); height: var(--w-toolbar); padding: 0 var(--s-5) 0 var(--s-6); border-bottom: 1px solid var(--c-line); }
  .head h2 { flex: none; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 550; }
  .fname { min-width: 0; overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: nowrap; }
  .head .dim { flex: none; font-size: var(--fs-sm); }
  .head :global(.pm) { margin-left: 0; }
  .export { position: relative; flex: none; }
  .emenu { position: absolute; z-index: 40; top: calc(100% + var(--s-2)); right: 0; width: 320px; max-height: 60dvh; overflow-y: auto; animation: none; }
  .emenu [role='menuitem'] { flex: none; gap: var(--s-5); }
  .editors { border-top: 1px solid var(--c-line); margin: var(--s-2) 0 0; padding: var(--s-3) var(--s-4); color: var(--c-muted); font-size: var(--fs-sm); }
  .emenu [aria-disabled='true'] { color: var(--c-faint); cursor: default; }
  .emenu [aria-disabled='true']:hover { background: transparent; }
  .what { display: flex; align-items: center; gap: var(--s-3); flex: none; white-space: nowrap; }
  .detail { flex: 1; min-width: 0; overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); text-align: right; text-overflow: ellipsis; white-space: nowrap; }
  .emenu [aria-disabled='true'] .detail { color: var(--c-faint); }
  .stage { position: relative; flex: 1; min-height: 0; display: grid; place-items: center; background: var(--c-media-bg); }
  .stage video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  /* place-items also centres the children of a block box: back to normal for the panes that scroll */
  .stage.scrolls { background: var(--c-bg); display: block; place-items: normal; overflow: auto; padding: var(--s-8); }
  .stage.text { background: var(--c-surface); }
  .stage.empty { background: var(--c-surface); }

  /* thumbnails: three across, the result of the checks as a line under each */
  .unmade:not(:empty) { padding: 0 var(--s-5) var(--s-4) var(--s-6); }
  .grid3 { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-6); }
  .th { position: relative; display: block; width: 100%; padding: 0; border: 0; border-radius: var(--r-md); overflow: hidden; background: var(--c-raised); outline: 2px solid transparent; outline-offset: 2px; }
  .th[aria-pressed='true'], .th.selected { outline-color: var(--c-text); }
  .th img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; }
  .best { display: inline-flex; align-items: center; gap: var(--s-2); color: var(--c-success); }
  .cap { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s-4); margin-top: var(--s-4); font-size: var(--fs-sm); }
  .rejected { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--s-3); aspect-ratio: 16 / 9; min-height: min-content; padding: var(--s-3); text-align: center; overflow-wrap: anywhere; }
  .rejected .gate.bad { color: var(--c-muted); }
  .rejected .btn { max-width: 100%; white-space: normal; height: auto; min-height: var(--h-sm); }
  .view { padding: 0; border: none; background: transparent; color: var(--c-muted); font: inherit; text-decoration: underline; cursor: pointer; }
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
    .view, .rejected .btn { min-height: var(--h-touch); }
    .copy { opacity: 1; }
    .orow { margin-bottom: var(--s-4); }
    .checks summary { min-height: var(--h-touch); }
    .head { height: auto; min-height: var(--w-toolbar); padding-top: var(--s-2); padding-bottom: var(--s-2); }
    .head :global(.pm) { margin-right: var(--s-4); }
    .formats .seg { flex-wrap: wrap; }
    .grid3 { gap: var(--s-6); }
    .emenu [role='menuitem'] { min-height: var(--h-touch); margin-bottom: var(--s-4); }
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
    .stage:has(video) { width: 100%; aspect-ratio: 16 / 9; min-height: 0; max-height: 52dvh; }
    .stage.scrolls { overflow: visible; padding: var(--s-6); }
  }
  @media (max-width: 600px) {
    .grid3 { grid-template-columns: 1fr; }
    .rejected { aspect-ratio: auto; flex-direction: row; justify-content: space-between; }
    .fname, .head .dim { display: none; }
    .emenu { width: min(320px, calc(100vw - 2 * var(--s-6))); }
    .peek { padding: var(--s-6) var(--s-4) var(--s-10); }
  }
</style>
