<script lang="ts">
  import CopilotChoice from '../components/CopilotChoice.svelte';
  import type { CopilotLevel } from '../lib/types';
  let copilot = $state<CopilotLevel>('off');
  import { keepTyped, readTyped, typedKey } from '../lib/typed';
  import { needsServer } from '../lib/needsServer.svelte';
  import { onMount, tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError, partSent } from '../lib/api';
  import type { ProfileRow, Take, TakeFile } from '../lib/types';
  import { cleanProfileDescription, compareProfiles, fmtBytes, groupProfiles, profileName, suggestTakeName, takeNameProblem } from '../lib/home';
  import { hub } from '../lib/hub.svelte';
  import { autonomy, type Autonomy, runRequestFor } from '../lib/autonomy.svelte';
  import { dropped } from '../lib/dropped';
  import { shell } from '../lib/shell.svelte';
  import { isActive, uploads, uploadText, type UploadRow } from '../lib/uploads.svelte';
  import { describeAutonomy, startsLower } from '../lib/autonomy-text';
  import { pipelineLayout } from '../lib/pipelineGraph';
  import { stepName } from '../lib/stepNames';
  import Toolbar from '../components/Toolbar.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import ImportFrom from '../components/ImportFrom.svelte';
  import { copying, type HereFile } from '../lib/imports';
  import ModeChip from '../components/ModeChip.svelte';

  let { take = null }: { take?: string | null } = $props();
  // the storyboard of this project asked for a shot: add it and go back there (#849)
  const forBoard = app.route.section === 'footage' && !!app.caps.storyboard;
  type Step = 'name' | 'footage' | 'profile' | 'start';
  const STEPS: { id: Step; label: string }[] = [{ id: 'name', label: 'Name' }, { id: 'footage', label: 'Footage' }, { id: 'profile', label: 'Choices' }, { id: 'start', label: 'Start' }];
  // These seed a keyed instance; App remounts the view when the route's take changes.
  // svelte-ignore state_referenced_locally
  let step = $state<Step>(take ? 'footage' : 'name');
  // svelte-ignore state_referenced_locally
  let name = $state(take ?? ''); let touched = $state(false); let creating = $state(false); let exists = $state(false);
  let folder = $state(''); let title = $state(''); const called = $derived(title || take || ''); let files = $state<TakeFile[]>([]); let other = $state(0); let growing = $state<Set<string>>(new Set()); let loadedFiles = $state(false);
  let fileError = $state(false);
  let profileError = $state(false);
  let profiles = $state<ProfileRow[] | null>(null); let profile = $state((hub.picked ?? hub.forProfile) || 'talking-head'); let startingRun = $state(false); let copied = $state(false); let nameInput = $state<HTMLInputElement | null>(null);
  // what is on its way belongs to the app (lib/uploads.svelte.ts): leaving this page changes nothing about it
  const mine = $derived(take ? uploads.of(take).filter((u) => !u.checking || !files.some((f) => f.name === u.name)) : []);
  /** What has arrived is a file of the project at once, also before the list was read again. */
  const present = $derived<Pick<TakeFile, 'name' | 'size' | 'kind'>[]>([...files, ...uploads.rows.filter((u) => u.take === take && u.state === 'done' && !u.listed && !files.some((f) => f.name === u.name)).map((u) => ({ name: u.name, size: u.size, kind: /\.(wav|flac|m4a|mp3|aac|ogg|opus)$/i.test(u.name) ? 'audio' as const : 'video' as const }))]);
  const unfinished = $derived.by(() => { void uploads.rows.length; return take && loadedFiles ? partSent.unfinished(take).filter((n) => !present.some((f) => f.name === n) && !mine.some((u) => u.name === n)) : []; });
  let sentHere = false; let picker = $state<HTMLButtonElement | null>(null); let announce = $state(''); let dragging = $state(false); let fileInput = $state<HTMLInputElement | null>(null);
  let arrived = $state<HereFile[]>([]); // recordings that are with the server and wait for a project
  $effect(() => { if (!take && app.caps.imports) app.client.imports().then((i) => { arrived = i.here ?? []; }, () => {}); });
  let importing = $state(false); // the server is copying a file into this project
  let advancedOpen = $state(false);
  const problem = $derived(takeNameProblem(name.trim())); const idx = $derived(STEPS.findIndex((s) => s.id === step));
  const ready = $derived(!fileError && files.length > 0 && growing.size === 0 && !importing && !mine.some(isActive));
  $effect(() => { autonomy.profile = profile; });
  // the style that was chosen is still chosen when somebody comes back to a project they started
  untrack(() => { if (take && !hub.picked && !hub.forProfile) profile = readTyped<string>(typedKey(take, '', 'style')) ?? profile; });
  $effect(() => { if (take) keepTyped(typedKey(take, '', 'style'), profile); });
  // "Change" in the last step's list opens the step that holds the choice; Continue there comes straight back.
  let changing = $state(false);
  function change(to: Step, open = false) { changing = true; if (open) advancedOpen = true; step = to; }
  function onward(to: Step) { step = changing ? 'start' : to; changing = false; }
  const autonomyText = $derived(describeAutonomy(autonomy.level, null).text);
  const autonomyName = $derived(({ 'hands-off': 'Hands-off', guided: 'Guided', 'hands-on': 'Hands-on' } as const)[autonomy.level]);
  const choiceSummary = $derived(`${autonomyName}${autonomy.lowered ? ', as this profile starts' : ''}, all steps on`);
  const stages = ['ingest', 'transcribe', 'cut', 'picture', 'audio', 'captions', 'render'];
  const graph = pipelineLayout({ order: stages, deps: { ingest: [], transcribe: ['ingest'], cut: ['transcribe'], picture: ['cut'], audio: ['cut'], captions: ['cut'], render: ['picture', 'audio', 'captions'] } });
  async function focusStep(current: Step) { await tick(); window.scrollTo({ top: 0 }); document.querySelector('.new-project')?.scrollTo({ top: 0 }); document.getElementById(`h-${current}`)?.focus({ preventScroll: true }); }
  let firstStep = true;
  $effect(() => { const current = step; if (firstStep) { firstStep = false; return; } announce = `Step ${idx + 1} of ${STEPS.length}: ${STEPS[idx].label}`; void focusStep(current); });

  // a project somebody started here and that has not run yet: it is gone on with, not made twice
  let asked = $state<Take | null>(null);
  const begun = $derived.by(() => { const n = name.trim(); return !take || n !== take ? [asked, ...shell.takes].find((t) => t?.take === n && t.started && !t.runs.length) ?? null : null; });
  function goOn(t: Take) { if (t.hidden) void app.client.hideTake(t.take, false).catch(() => undefined); app.go({ view: 'new', take: t.take, section: undefined }); }
  async function create(existOk = false) { touched = true; if (problem) return; if (take && name.trim() === take) { onward('start'); return; } creating = true; try { const r = await app.client.newTake(name.trim(), existOk); folder = r.path; exists = false; app.go({ view: 'new', take: r.take }); } catch (e) { if (e instanceof ApiError && e.status === 409) { asked = await app.client.takes().then((all) => all.find((t) => t.take === name.trim()) ?? null, () => null); exists = true; } else app.error(e, 'Could not create the project folder'); } finally { creating = false; } }
  let last = new Map<string, string>();
  /** Asks for itself what the server can do when the page is so new that this is not known yet. */
  async function stillCopying(name: string): Promise<boolean> {
    try {
      const caps = app.capsLoaded ? app.caps : await app.client.capabilities();
      return !!caps.imports && (await app.client.imports(name)).files.some(copying);
    } catch { return false; }
  }
  async function poll() {
    if (!take) return;
    try {
      const r = await app.client.files(take); fileError = false; folder = r.path; title = r.title ?? ''; other = r.other; const nextGrowing = new Set<string>(); const ours = new Set(uploads.rows.filter((u) => u.take === take && u.state === 'done').map((u) => u.name));
      const sig = (f: TakeFile) => `${f.size}:${f.mtime}`; for (const f of r.files) if (!ours.has(f.name) && last.get(f.name) !== sig(f)) nextGrowing.add(f.name);
      last = new Map(r.files.map((f) => [f.name, sig(f)])); growing = nextGrowing; files = r.files; uploads.seen(take, r.files);
      if (!loadedFiles && !forBoard && r.files.length && step === 'footage' && !sentHere && !uploads.of(take).length) {
        // not past a file that is still being copied in
        const more = await stillCopying(take);
        if (!more && step === 'footage') step = 'profile';
      }
      loadedFiles = true;
    } catch (e) { fileError = true; if (e instanceof ApiError && e.status === 404) { app.error(e, `No project called ${take}`); app.go({ view: 'new', take: null }); } }
  }
  onMount(() => {
    if (take && (hub.picked || hub.forTake === take)) step = 'profile'; // back from the shared styles
    hub.forTake = null; hub.forProfile = '';
    hub.picked = null;
    if (!take) { if (!name) name = suggestTakeName(); queueMicrotask(() => nameInput?.select()); return; }
    void focusStep(step);
    const waiting = dropped.take(); // footage dropped on the project list or the first-run sheet
    if (waiting.length) { step = 'footage'; send(waiting); }
    let timer: ReturnType<typeof setTimeout> | undefined; let stopped = false; const loop = async () => { await poll(); if (!stopped) timer = setTimeout(loop, 2000); }; void loop();
    return () => { stopped = true; clearTimeout(timer); uploads.left(take); };
  });
  const MEDIA = /\.(mp4|mov|mkv|webm|m4v|avi|mts|wav|flac|m4a|mp3|aac|ogg|opus)$/i;
  function send(list: FileList | File[]) {
    if (!take || !app.caps.upload) return;
    const good = [...list].filter((file) => MEDIA.test(file.name));
    for (const file of list) if (!MEDIA.test(file.name)) app.toast('error', `${file.name} is not a video or audio file`);
    sentHere = true;
    uploads.add(take, good);
  }
  $effect(() => { if (uploads.said) announce = uploads.said; });
  // a file arrived: the project's own list shows it at once
  const arrivals = $derived(uploads.rows.filter((u) => u.take === take && u.state === 'done').length);
  $effect(() => { if (arrivals) untrack(() => void poll()); });
  /** Its row goes: the focus stays in the list, or goes back to the button that adds files. */
  async function cancel(e: MouseEvent, u: UploadRow) {
    const rows = [...document.querySelectorAll('.file-list .file')]; const at = rows.indexOf((e.currentTarget as HTMLElement).closest('.file')!);
    uploads.cancel(u.id); await tick();
    const left = document.querySelectorAll<HTMLElement>('.file-list .file'); (left[Math.min(at, left.length - 1)]?.querySelector<HTMLElement>('button') ?? picker)?.focus();
  }
  function drop(e: DragEvent) { e.preventDefault(); dragging = false; if (e.dataTransfer?.files.length) send(e.dataTransfer.files); }
  async function copyPath() { try { await navigator.clipboard.writeText(folder); copied = true; setTimeout(() => (copied = false), 1600); } catch { const el = document.getElementById('folder-path'); if (el) getSelection()?.selectAllChildren(el); app.toast('info', 'Path selected: press Ctrl+C or Cmd+C to copy it'); } }
  async function loadProfiles() {
    try {
      const rows = await app.client.profiles();
      autonomy.know(rows);
      profiles = rows.filter((p) => p.name !== 'base').sort((a, b) => compareProfiles(a.name, b.name));
      if (!profiles.some((p) => p.name === profile)) profile = profiles[0]?.name ?? '';
    } catch { profileError = true; }
  }
  $effect(() => { if (step === 'profile' && profiles === null && !profileError) void loadProfiles(); });
  // the person approves the storyboard before anything is rendered: a run started here would only wait for it
  const boardFirst = $derived(!!app.caps.storyboard && !!app.caps.storyboard_approval && autonomy.level !== 'hands-off');
  async function makeBoard() { if (!take) return; startingRun = true; try { await app.client.storyboardMake(take, profile); app.go({ view: 'storyboard', take, profile, section: undefined }); } catch (e) { app.error(e, `Could not start ${take}`); } finally { startingRun = false; } }
  async function startRun() { if (!take) return; startingRun = true; try { await app.client.run(take, runRequestFor(profile, autonomy.level, app.caps.signoff, copilot, app.caps.storyboard_approval)); app.go({ view: 'run', take, profile }); } catch (e) { app.error(e, `Could not start ${take}`); } finally { startingRun = false; } }
  const profileDescriptions: Record<string, string> = {
    'talking-head': 'One person to camera with clean cuts and captions.',
    'screen-tutorial': 'Screen recording, voice and optional camera.',
    'short-vertical': 'Creates a vertical edit for short-form video.',
    shorts: 'Creates a vertical edit for short-form video.',
    'voiceover-essay': 'Builds a narrated edit around supporting footage.',
    'news-explainer': 'Shapes a clear, paced news explanation.',
    vlog: 'Tightens a personal, camera-led story.',
  };
  const description = (p: ProfileRow) => p.name === 'gameplay' ? 'Tightens silences and adds captions.' : p.name === 'podcast-2cam' ? 'Uses the wide shot only.' : cleanProfileDescription(p.description) || profileDescriptions[p.name] || 'A saved editing profile.';
  const groups = $derived(groupProfiles(profiles ?? []));
  /** Two profiles that read the same: only then does a card say which is which. */
  const twin = (id: string) => (profiles ?? []).filter((p) => profileName(p.name) === profileName(id)).length > 1;
  const basic = (id: string) => id === 'gameplay' || id === 'podcast-2cam';
</script>

{#snippet choice(what: string, value: string, label: string, go: () => void, about = '', mine: Autonomy | null = null)}
  <div><dt>{what}</dt><dd>{value}{#if about}<small>{about}</small>{/if}</dd>{#if mine}<button class="btn mine" onclick={() => autonomy.set(mine)}>Work {mine}</button>{/if}<button class="btn ghost" aria-label={label} onclick={go}>Change</button></div>
{/snippet}

<Toolbar crumbs={[{ label: 'Projects', href: '#/' }, { label: 'New project' }]} />
<main class="new-project"><p class="sr-only" role="status">{announce}</p>
  {#if app.capsLoaded && !app.caps.new_take}
    <div class="unavailable panel"><EmptyState icon="folder" title="New projects are not available"><p>This server can show existing projects, but it cannot create project folders from Studio.</p><a class="btn" href="#/">Back to projects</a></EmptyState></div>
  {:else}
    <div class="wrap"><div class="top"><a class="btn ghost" href="#/"><Icon name="back" />All projects</a><h1>New project {#if take}<span>{called}</span>{/if}</h1></div>
      <ol class="stepper" aria-label="Steps">{#each STEPS as item, i (item.id)}<li class:done={i < idx} class:current={i === idx} aria-current={i === idx ? 'step' : undefined}><span class="dot">{#if i < idx}<Icon name="check" />{:else}{i + 1}{/if}</span><span>{item.label}</span></li>{/each}</ol>
      {#if step === 'name'}
        <section class="panel step" aria-labelledby="h-name"><h2 id="h-name" tabindex="-1">Name your project</h2><p class="help">{take ? `Another name makes a new, empty folder. The footage stays in ${called}.` : 'This becomes the folder for your footage and everything the edit produces.'}</p>
          <form class="name-row" onsubmit={(e) => { e.preventDefault(); void create(); }}><label>Project name<input bind:this={nameInput} bind:value={name} maxlength="128" autocomplete="off" spellcheck={false} aria-invalid={touched && !!problem} aria-describedby="name-msg" oninput={() => (exists = false)} /></label><button use:needsServer class="btn primary" type="submit" disabled={creating}>{creating ? 'Creating folder…' : take && name.trim() === take ? 'Keep this name' : 'Create folder'}<Icon name="next" /></button></form>
          <p id="name-msg" class="message" class:error={touched && !!problem}>{touched && problem ? problem : 'Letters, digits, spaces, dots, dashes and underscores.'}</p>
          {#if arrived.length}<p class="help" role="status">{arrived.length === 1 ? `${arrived[0].name} is already in your account. You can use it in the next step.` : `${arrived.length} recordings are already in your account. You can use them in the next step.`}</p>{/if}
          {#if begun}<div class="exists" role="status"><p>You already started <b>{begun.take}</b>.</p><button class="btn" onclick={() => goOn(begun!)}>Continue it</button></div>{:else if exists}<div class="exists" role="alert"><p>A folder called <b>{name.trim()}</b> already exists.</p><button class="btn" onclick={() => create(true)}>Use it</button></div>{/if}
        </section>
      {:else if step === 'footage'}
        <section class="panel step" aria-labelledby="h-footage"><h2 id="h-footage" tabindex="-1">Add footage</h2><p class="help">Use one recording, or camera, screen and audio files from the same take.</p>
          <div class="footage-grid">
            {#if app.caps.upload}<div class="drop" class:dragging role="group" aria-label="Upload footage" ondragover={(e) => { e.preventDefault(); dragging = true; }} ondragleave={() => (dragging = false)} ondrop={drop}><Icon name="upload" size={28} /><strong>Drop video or audio here</strong><span>or</span><button class="btn" bind:this={picker} onclick={() => fileInput?.click()}>Choose files</button><input bind:this={fileInput} hidden type="file" aria-label="Footage files" multiple accept="video/*,audio/*,.mkv,.mts" onchange={(e) => { const f = e.currentTarget.files; if (f?.length) send([...f]); e.currentTarget.value = ''; }} /></div>{:else}<p class="capability">Uploading is not available on this server. Copy footage into the project folder instead.</p>{/if}
            {#if app.caps.imports && take}<ImportFrom {take} bind:busy={importing} onannounce={(text) => (announce = text)} onarrived={poll} />{/if}
            {#if folder || !loadedFiles}<div class="folder"><strong>Or copy files into the project folder</strong><div class="path"><code id="folder-path" class="mono" title={folder}>{folder || '…'}</code><button class="btn" disabled={!folder} onclick={copyPath}><Icon name={copied ? 'check' : 'copy'} />{copied ? 'Copied' : 'Copy'}</button></div><p>Files copied here appear below when they are ready.</p></div>{/if}
          </div>
          <div class="file-list"><h3>In this project</h3>{#each unfinished as name (name)}<p class="unsent"><Icon name="warn" size={14} /><span>{name} was not sent to its end. Add it again: it goes on where it stopped.</span></p>{/each}{#each mine as u (u.id)}<div class="file" data-state={u.state}><Icon name="upload" /><span class="name" title={u.name}>{u.name}</span>{#if u.state === 'failed'}<span class="error" role="alert">{uploadText(u)}</span>{#if !u.taken}<button class="btn sm" aria-label="Try {u.name} again" onclick={() => uploads.retry(u.id)}>Try again</button>{/if}<button class="btn sm ghost" aria-label="Remove {u.name} from this list" onclick={(e) => cancel(e, u)}>Remove</button>{:else}<span class="how num">{uploadText(u)}{u.again ? ' · Already here' : ''}</span><button class="btn sm ghost" aria-label="Cancel {u.name}" onclick={(e) => cancel(e, u)}>Cancel</button><progress max={u.size} value={u.sent} aria-label="Upload of {u.name}"></progress>{/if}</div>{/each}
            {#if fileError && !(loadedFiles && (app.lost || mine.some((u) => u.state === 'paused')))}<div role="alert">Could not list footage. <button class="btn" onclick={poll}>Try again</button></div>
            {:else if !loadedFiles}<p role="status">Loading footage…</p>
            {:else if present.length}<ul data-testid="take-files">{#each present as file (file.name)}<li><Icon name={file.kind === 'audio' ? 'note' : 'film'} /><span>{file.name}</span><small>{fmtBytes(file.size)}</small><small>{take && uploads.already(take, file.name) ? 'Already here' : growing.has(file.name) ? 'copying' : 'ready'}</small></li>{/each}</ul>{:else if !mine.length}<p class="waiting" role="status">{importing ? 'Your file appears here when it is copied.' : 'Waiting for footage…'}</p>{/if}{#if other}<p class="help">{other} other file{other === 1 ? '' : 's'} ignored.</p>{/if}
          </div><div class="nav">{#if forBoard}<button class="btn primary" disabled={!ready} onclick={() => app.go({ view: 'storyboard', take, section: undefined })}>Back to the storyboard</button>{:else}<a class="btn ghost" href="#/">Finish later</a><button class="btn primary" disabled={!ready} onclick={() => onward('profile')}>Continue<Icon name="next" /></button>{/if}</div>
        </section>
      {:else if step === 'profile'}
        <section class="panel step pick" aria-labelledby="h-profile"><h2 id="h-profile" tabindex="-1">Choose how this project runs</h2><p class="help">Pick the profile that fits your video. You can leave the rest as it is.</p>
          {#if profileError || profiles?.length === 0}
            <div role="alert">{profileError ? 'Could not load profiles.' : 'No profiles available.'} <button class="btn" onclick={() => { profiles = null; profileError = false; }}>Try again</button></div>
          {:else if profiles === null}<div class="profile-grid" aria-busy="true">{#each [1,2,3] as n}<div class="choice skeleton" aria-hidden="true">{n}</div>{/each}</div>{:else}<fieldset class="profiles"><legend class="sr-only">Profile</legend>{#each groups as group (group.name)}<div class="pgroup" role="group" aria-label={group.name}><h3 class="label">{group.name}</h3><div class="profile-grid">{#each group.items as item (item.name)}<label class="profile" title={description(item)}><input type="radio" name="profile" value={item.name} bind:group={profile} /><span class="choice"><span class="profile-title"><b>{profileName(item.name)}</b>{#if basic(item.name)}<span class="basic-tag">Basic</span>{/if}</span><small class="says">{description(item)}</small>{#if twin(item.name)}<small class="profile-id">{item.name}</small>{/if}</span></label>{/each}</div></div>{/each}</fieldset>
            {#if app.caps.hub}<a class="btn ghost more-styles" href="#/styles" onclick={() => { hub.forTake = take; hub.forProfile = profile; }}><Icon name="search" />Find more styles</a>{/if}{/if}
          <details class="advanced" bind:open={advancedOpen}><summary aria-expanded={advancedOpen}><span class="advanced-title"><span class="advanced-chevron"><Icon name="chevron-down" /></span>How often to ask, and the steps</span><small>{choiceSummary}</small></summary><div class="advanced-body"><div class="mode-row"><div><h3>How often to ask</h3><p data-testid="autonomy-says">{autonomyText}</p></div><ModeChip /></div><div><h3>Pipeline preview</h3><div class="pipeline" aria-label="Pipeline preview">{#each graph.levels as level, i}<div class="level">{#each level.stages as stage}<span class="chip">{stepName(stage)}</span>{/each}</div>{#if i < graph.levels.length - 1}<Icon name="next" />{/if}{/each}</div></div><div><h3>On the command line</h3><p class="help">This profile is called <code class="mono">{profile}</code> there: <code class="mono">--profile {profile}</code></p></div></div></details>
         
          <div class="nav"><button class="btn ghost" onclick={() => (step = 'footage')}><Icon name="back" />Footage</button><button class="btn primary" disabled={!profiles?.length} onclick={() => onward('start')}>Continue<Icon name="next" /></button></div>
        </section>
      {:else}
        <section class="panel step last" aria-labelledby="h-start"><h2 id="h-start" tabindex="-1">Ready to start</h2><dl class="summary">
            {@render choice('Project', called, 'Change the project name', () => { name = take ?? ''; change('name'); })}
            {@render choice('Footage', `${files.length} file${files.length === 1 ? '' : 's'}`, 'Change the footage', () => change('footage'))}
            {@render choice('Profile', profileName(profile), 'Change the profile', () => change('profile'))}
            {@render choice('How often to ask', autonomyName, 'Change how often to ask', () => change('profile', true), autonomy.lowered ? startsLower(autonomy.level, autonomy.lowered) : autonomyText, autonomy.lowered)}
            {#if take && app.caps.copilot}<div class="with-choice"><dt>Co-pilot</dt><dd><CopilotChoice named={false} {take} {profile} bind:level={copilot} /></dd></div>{/if}
          </dl><p class="help">{boardFirst ? 'You see the video as a storyboard first. Nothing is rendered before you approve it.' : app.caps.storyboard ? 'The storyboard shows you the video before anything is rendered. The full run makes the finished video by itself.' : 'The run opens as soon as it starts, so you can watch its progress and decisions.'}</p><div class="nav"><button class="btn ghost" onclick={() => (step = 'profile')}><Icon name="back" />Choices</button>{#if !boardFirst}<button use:needsServer class="btn" class:primary={!app.caps.storyboard} disabled={startingRun || !files.length} onclick={startRun}><Icon name="play" />Start run</button>{/if}{#if app.caps.storyboard}<button use:needsServer class="btn primary" disabled={startingRun || !files.length} onclick={makeBoard}>Make storyboard</button>{/if}</div></section>
      {/if}
    </div>
  {/if}
</main>

<style>
  .new-project { flex: 1; min-width: 0; overflow: auto; padding: var(--s-8) var(--s-9) var(--s-11); }.wrap { width: 100%; max-width: 960px; min-width: 0; margin: 0 auto; }.unavailable { max-width: 680px; min-height: 360px; margin: var(--s-11) auto; }
  .top { min-width: 0; margin-bottom: var(--s-6); }.top .btn { margin-left: calc(var(--s-4) * -1); }.top h1 { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--s-4); min-width: 0; font-size: var(--fs-2xl); }.top h1 span { min-width: 0; overflow-wrap: anywhere; color: var(--c-muted); font-size: var(--fs-lg); font-weight: 500; }
  .stepper { display: grid; grid-template-columns: repeat(4,1fr); gap: var(--s-4); list-style: none; padding: 0; margin: 0 0 var(--s-6); }.stepper li { display: flex; align-items: center; gap: var(--s-4); color: var(--c-faint); }.stepper .dot { width: 28px; height: 28px; display: grid; place-items: center; background: transparent; border: 1px solid var(--c-line); border-radius: var(--r-xs); }.stepper .current { color: var(--c-text); }.stepper .current .dot { color: var(--c-accent-text); background: var(--c-accent); }.stepper .done { color: var(--c-muted); }
  .step { min-width: 0; padding: var(--s-8); display: flex; flex-direction: column; gap: var(--s-6); }.step h2 { font-size: var(--fs-xl); }.step h2:focus { outline: none; }.help, .folder p, .mode-row p, .waiting { color: var(--c-muted); }
  label { display: grid; gap: var(--s-4); font-weight: 600; }.name-row { display: grid; grid-template-columns: 1fr auto; gap: var(--s-6); align-items: end; }input { min-height: 40px; width: 100%; padding: 0 var(--s-4); border: 1px solid var(--c-line-strong); border-radius: var(--r-sm); background: var(--c-bg); color: var(--c-text); }.message { color: var(--c-faint); font-size: var(--fs-sm); }.message.error, .file .error { color: var(--c-danger); }.exists { display: flex; align-items: center; gap: var(--s-4); padding: var(--s-4); border: 1px solid var(--c-warning); border-radius: var(--r-sm); }.exists p { flex: 1; }
  .footage-grid { display: grid; gap: var(--s-5); min-width: 0; }.drop, .folder, .capability { min-width: 0; padding: var(--s-8); border: 1px dashed var(--c-line-strong); border-radius: var(--r-md); display: flex; flex-direction: column; justify-content: center; align-items: center; gap: var(--s-4); text-align: center; }.drop { min-height: 220px; }.drop.dragging { background: var(--c-accent-soft); border-color: var(--c-accent); }.folder { min-height: 0; padding: var(--s-5) var(--s-6); align-items: stretch; text-align: left; border-style: solid; background: var(--c-raised); }.path { display: flex; align-items: center; gap: var(--s-4); min-width: 0; }.path code { flex: 1; min-width: 0; overflow: hidden; padding: var(--s-2) var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg); color: var(--c-muted); font-size: var(--fs-sm); text-overflow: ellipsis; white-space: nowrap; }.folder p { font-size: var(--fs-sm); }
  .file-list { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s-4); }.file-list h3 { font-size: var(--fs-md); }.file-list ul { list-style: none; padding: 0; margin: 0; border: 1px solid var(--c-line); border-radius: var(--r-sm); }.file-list li, .file { display: flex; align-items: center; gap: var(--s-4); padding: var(--s-4) var(--s-6); }.file-list li + li { border-top: 1px solid var(--c-line); }.file-list li span, .file > .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; }.file-list small { color: var(--c-muted); }.file { flex-wrap: wrap; }/* why it failed takes a line of its own */ .file[data-state='failed'] { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; gap: var(--s-2) var(--s-4); }.file[data-state='failed'] > :is(.how, .error) { grid-area: 2 / 2 / 3 / -1; }.file[data-state='failed'] button:last-of-type { grid-column: 4; }.file > .name { min-width: 8em; white-space: nowrap; }.file .how { color: var(--c-muted); font-size: var(--fs-sm); }.file .error { font-size: var(--fs-sm); }.file progress { flex: 0 0 100%; height: 2px; border: 0; border-radius: var(--r-xs); background: var(--c-line); appearance: none; }.file progress::-webkit-progress-bar { background: var(--c-line); }.file progress::-webkit-progress-value { background: var(--c-text); }.file progress::-moz-progress-bar { background: var(--c-text); }
  .profiles { display: grid; gap: var(--s-5); min-width: 0; margin: 0; padding: 0; border: 0; }.pgroup { min-width: 0; }.pgroup h3 { margin-bottom: var(--s-2); }.profile-grid { display: grid; grid-template-columns: repeat(auto-fill,minmax(240px,1fr)); gap: var(--s-3) var(--s-4); }.profile { position: relative; }.profile input { position: absolute; opacity: 0; width: 1px; min-height: 1px; }.choice { height: 100%; min-height: 56px; display: flex; flex-direction: column; gap: 0; padding: var(--s-3) var(--s-5); border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-surface); }.profile-title { display: flex; align-items: center; gap: var(--s-4); }.choice small { color: var(--c-muted); font-weight: 400; }/* two lines at most; the chosen one says all of it */ .choice .says { display: -webkit-box; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; font-size: var(--fs-sm); line-height: var(--lh-sm); }.profile input:checked + .choice .says { -webkit-line-clamp: none; line-clamp: none; }.choice .profile-id { color: var(--c-faint); font-size: var(--fs-sm); }.basic-tag { padding: 1px var(--s-4); border: 1px solid var(--c-line-strong); border-radius: var(--r-xs); color: var(--c-muted); font-size: var(--fs-sm); font-weight: 500; }.profile input:checked + .choice { border-color: var(--c-accent); background: var(--c-accent-soft); }.profile input:focus-visible + .choice { outline: 2px solid var(--c-focus); outline-offset: 2px; }
  .more-styles { justify-self: start; align-self: flex-start; margin-left: calc(var(--s-5) * -1); }
  .advanced { border-top: 1px solid var(--c-line); padding-top: var(--s-6); }.advanced summary { min-height: 44px; display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); color: var(--c-text); font-weight: 600; list-style: none; }.advanced summary::-webkit-details-marker { display: none; }.advanced summary small { color: var(--c-muted); font-weight: 400; text-align: right; }.advanced-title { display: flex; align-items: center; gap: var(--s-4); }.advanced-chevron { display: flex; transition: transform 150ms ease; }.advanced[open] .advanced-chevron { transform: rotate(180deg); }.advanced-body { display: grid; gap: var(--s-8); padding: var(--s-6) 0; }.mode-row { display: flex; justify-content: space-between; gap: var(--s-6); }.pipeline { display: flex; align-items: center; gap: var(--s-4); overflow-x: auto; padding: var(--s-4) 2px; }.level { display: flex; flex-direction: column; gap: var(--s-2); }
  /* the choices made, one line each */
  .summary { margin: 0; border: 1px solid var(--c-line); border-radius: var(--r-sm); }.summary > div { display: grid; grid-template-columns: 160px minmax(0, 1fr) auto; align-items: center; gap: 0 var(--s-5); min-height: var(--h-touch); padding: var(--s-1) var(--s-4) var(--s-1) var(--s-5); }.summary > div + div { border-top: 1px solid var(--c-line); }.summary > :global(div:has(.mine)) { grid-template-columns: 160px minmax(0, 1fr) auto auto; }.summary dt { color: var(--c-muted); }.summary dd { margin: 0; overflow-wrap: anywhere; font-weight: 600; }.summary dd small { display: inline-block; margin-left: var(--s-4); color: var(--c-muted); font-weight: 400; }
  .with-choice dd { grid-column: 2 / -1; font-weight: 400; }.with-choice :global(.choice) { justify-content: space-between; padding: 0; }.with-choice :global(label) { order: 1; }.with-choice :global(#copilot-help) { flex: 1 1 200px; }
  /* Start and Continue stay in view, whatever the text's size; the room under the page is the wrap's, so that nothing shows below the bar */
  .new-project:has(.nav) { padding-bottom: 0; }.new-project:has(.nav) .wrap { padding-bottom: var(--s-6); }
  .last { gap: var(--s-5); }:is(.last, .pick) .nav { position: sticky; bottom: 0; z-index: 1; border-radius: 0 0 var(--r-md) var(--r-md); margin-bottom: calc(-1 * var(--s-6)); padding-bottom: var(--s-6); background: var(--c-surface); }.last .nav .btn:first-child { margin-right: auto; }
  .nav { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--s-4); padding-top: var(--s-6); border-top: 1px solid var(--c-line); }
  @media (max-width: 700px) { .new-project { padding: var(--s-6); }.step { padding: var(--s-6); }.stepper li { flex-direction: column; font-size: var(--fs-sm); }.name-row { grid-template-columns: 1fr; }.name-row .btn { width: 100%; }.profiles { gap: var(--s-3); }.pgroup h3 { margin: 0; }.profile-grid { grid-template-columns: minmax(0,1fr); gap: 0; }.choice { min-height: var(--h-touch); justify-content: center; padding: 1px var(--s-4); border-color: transparent; }.choice .says { -webkit-line-clamp: 1; line-clamp: 1; }.advanced summary { align-items: flex-start; flex-direction: column; gap: var(--s-2); }.advanced summary small { padding-left: var(--s-8); text-align: left; }.mode-row { align-items: flex-start; flex-direction: column; }.pipeline { align-items: stretch; flex-direction: column; overflow: visible; }.level { flex-direction: row; flex-wrap: wrap; }.pipeline > :global(svg) { transform: rotate(90deg); align-self: center; }.file-list li { flex-wrap: wrap; }.file { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; gap: var(--s-2) var(--s-4); }.file > :is(.how, .error) { grid-area: 2 / 2 / 3 / -1; }.file button:last-of-type { grid-column: 4; }.file progress { grid-column: 1 / -1; width: 100%; }.nav .btn { min-width: 104px; }.last { padding: var(--s-5); gap: var(--s-4); }.last .nav { margin-bottom: calc(-1 * var(--s-5)); padding-bottom: var(--s-5); }.summary > div { grid-template-columns: minmax(0, 1fr) auto; min-height: 52px; }.summary > div > :global(.btn) { grid-area: 1 / 2 / 3 / 3; }.summary > :global(div:has(.mine)) { grid-template-columns: minmax(0, 1fr) auto; padding-bottom: var(--s-4); }.summary > div > :global(.btn.mine) { grid-area: 3 / 1; justify-self: start; }.summary dt { font-size: var(--fs-sm); line-height: var(--lh-sm); }.summary dd small { display: block; margin: 0; }.with-choice dd { grid-column: 1 / -1; } }
  .footage-grid .folder { padding: var(--s-6); margin-top: var(--s-4); }
  .unsent { display: flex; align-items: center; gap: var(--s-3); color: var(--c-muted); }
  .unsent :global(svg) { flex: none; color: var(--c-warning); }
</style>
