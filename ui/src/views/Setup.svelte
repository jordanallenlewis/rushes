<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { serviceGroups, serviceName, serviceProduct, type ServiceRow } from '../lib/aiServices';
  import { entry, languages, steps, type FirstSetup, type SetupPatch, type SetupStorage, type Step } from '../lib/firstSetup';
  import { choiceBody, currentChoice } from '../lib/setup';
  import { downloads } from '../lib/setupDownloads.svelte';
  import { planPlugins } from '../lib/setupPlugins';
  import { amount } from '../lib/localModels';
  import { setupTaste as taste } from '../lib/setupTaste.svelte';
  import { hub } from '../lib/hub.svelte';
  import { updates } from '../lib/updates.svelte';
  import { tools } from '../lib/tools.svelte';
  import { refusedFile } from '../lib/uploads.svelte';
  import { bytes } from '../lib/noticeModel';
  import type { Hardware, HardwareChoice as Choice, PairedWorker, TelemetryStatus } from '../lib/types';
  import AiChoice from '../components/AiChoice.svelte';
  import Appearance from '../components/Appearance.svelte';
  import DoctorCheck from '../components/DoctorCheck.svelte';
  import HardwareChoice from '../components/HardwareChoice.svelte';
  import Icon from '../components/Icon.svelte';
  import LocalModels from '../components/LocalModels.svelte';
  import ManagedInstalls from '../components/ManagedInstalls.svelte';
  import NoticeSettings from '../components/NoticeSettings.svelte';
  import OptionalTools from '../components/OptionalTools.svelte';
  import PluginSettings from '../components/PluginSettings.svelte';
  import ProductLogo from '../components/ProductLogo.svelte';
  import Shortcuts from '../components/Shortcuts.svelte';
  import UpdateSettings from '../components/UpdateSettings.svelte';
  import UsageReports from '../components/UsageReports.svelte';
  import SignIn from '../components/styles/SignIn.svelte';
  import Privacy from '../components/setup/Privacy.svelte';
  import Mesh from '../components/setup/Mesh.svelte';
  import Downloads from '../components/setup/Downloads.svelte';
  import FirstVideo from '../components/setup/FirstVideo.svelte';
  import Wordmark from '../components/Wordmark.svelte';
  import Interview from '../components/setup/Interview.svelte';
  import SpeechExample from '../components/setup/SpeechExample.svelte';
  import PluginExamples from '../components/setup/PluginExamples.svelte';
  import Computer from '../components/setup/Computer.svelte';
  import ProjectFolder from '../components/setup/ProjectFolder.svelte';
  import Taste from '../components/setup/Taste.svelte';

  let { section }: { section: string } = $props();
  let journal = $state.raw<FirstSetup>({ done: false });
  let step = $state<Step>('language');
  let change = $state(false);
  let busy = $state(false);
  let problem = $state('');
  let loaded = $state(false);
  let adding = $state(false);
  let sheet: HTMLElement;
  let title = $state<HTMLHeadingElement>();
  let body: HTMLDivElement;
  let video = $state<ReturnType<typeof FirstVideo>>();
  let storage = $state.raw<SetupStorage>();
  let checkingFolder = $state(false);
  let waitingFiles = $state.raw<File[]>([]);
  let hw = $state.raw<Hardware>();
  let failed = $state(false);
  let choice = $state<Choice>({ gpu: true, worker: false, reserve: 'run' });
  let workers = $state.raw<PairedWorker[]>([]);
  let picks = $state.raw<string[]>();
  let otherTools = $state(false);
  let privacy = $state.raw<TelemetryStatus>();
  let reports = $state(false);
  let automatic = $state<boolean>();
  let reverse = $state(false);
  const auto = $derived(automatic ?? updates.auto);
  let ai = $state.raw<ServiceRow>();
  let changedAI = $state(false);
  let alive = true;
  let checks: Promise<unknown>;

  const folderKey = (window as Window & { __RUSHES_UPDATES__?: string }).__RUSHES_UPDATES__;
  const at = $derived(steps.findIndex(s => s.id === step));
  const current = $derived(steps[at]);
  const owner = $derived(journal.owner === true);
  const root = $derived(storage?.disks[0]);
  const blocked = $derived(!storage || storage.disks.some(d => !d.ok || d.free < (d.reserve ?? 0)));
  const own = $derived(!!app.caps.new_take && !!app.caps.upload);
  const gpu = $derived(hw && choice.gpu && hw.gpu.available && !hw.gpu.missing ? hw.gpus.find(g => g.usable) : undefined);
  const postponed = $derived(journal.choices?.speech && journal.choices.speech.state !== 'saved');
  const modelSpace = $derived(postponed ? 0 : downloads.rows.groups.find(d => d.id === 'local')?.disk ?? 0);
  const extras = $derived(planPlugins(downloads.plugins, picks ?? journal.features, storage, modelSpace, downloads.connection));
  const total = $derived((postponed ? downloads.ffmpeg : downloads.bytes) + extras.bytes);
  const features = $derived(downloads.plugins.filter(p => p.setup_eligible && p.ready && journal.features?.includes(p.id)).map(p => p.id));
  const spoken = $derived(languages.find(([code]) => taste.language === code)?.[1] ?? taste.language);
  const writer = $derived(ai?.name ?? (journal.writer && journal.writer !== 'none' ? serviceName(journal.writer) : 'Built-in writing'));
  const writerLogo = $derived(ai ? ai.product : serviceProduct(journal.writer ?? ''));
  const speechAction = $derived(downloads.installing ? 'Continue' : downloads.canInstall && !downloads.offline ? 'Install and continue'
    : !downloads.rows.selected.length && downloads.rows.blocked.length ? 'Continue with the example' : downloads.count && !downloads.offline
    ? `Get ${downloads.count} ${downloads.count === 1 ? 'tool' : 'tools'}` : 'Use these tools');
  const action = $derived(step === 'video' && waitingFiles.length ? 'Open recording' : step === 'speech' ? speechAction
    : step === 'extras' && extras.ids.length ? extras.pending.length ? 'Install and continue' : 'Continue' : current.action);
  // A manual install occupies the same installer. Wait for the fresh inventory before accepting
  // the remaining choices. A runtime requested by setup already has a queue for these plugins.
  const choosingPlugins = $derived(step === 'language' || step === 'extras');
  const disabled = $derived(busy || ((choosingPlugins || step === 'speech') && downloads.checking) ||
    (choosingPlugins && (downloads.checkingPlugins || downloads.installingPlugins || (tools.busy && !downloads.installing))));
  const local = $derived(!choice.worker && !workers.some(w => w.devices.some(d => d.on)) &&
    (!journal.writer || journal.writer === 'none') && !changedAI && !downloads.rows.selected.some(r => r.option.computer !== 'local'));
  const reasons = $derived({
    language: '',
    computers: 'Pair another computer if you’d like help with larger edits.',
    projects: 'Keep the original recording and the finished video together.',
    taste: 'Compare the same interview in three tastes.',
    speech: 'Edit your video by choosing which words to keep.',
    extras: 'Choose plugins for new projects. The storyboard shows each suggestion for your approval. Built-in tools work offline.',
    privacy: 'Review what Rushes shares and what stays on this computer.',
    video: '',
  });

  async function checkFolder() {
    checkingFolder = true;
    try { storage = await app.client.setupStorage(); }
    catch { storage = undefined; }
    finally { checkingFolder = false; }
  }
  async function devices() {
    failed = false;
    try { hw = await app.client.hardware(); choice = currentChoice(hw); }
    catch { failed = true; }
  }
  async function load() {
    problem = '';
    loaded = false;
    try {
      journal = await app.client.setup();
      if (!journal.owner) { loaded = true; return; }
      // The desktop asks during installation. Keep its answer and any earlier setup choice.
      if (!journal.done && !folderKey && !journal.choices?.privacy) automatic = true;
      checks = Promise.all([devices(), checkFolder()]);
      if (app.caps.workers) void app.client.pairedWorkers().then(data => workers = data.workers).catch(() => undefined);
      if (app.caps.telemetry) void app.client.telemetry().then(data => {
        privacy = data; reports = data.sending;
      }).catch(() => undefined);
      if (app.caps.hub) void hub.load();
      await Promise.all([taste.load(journal.defaults ?? {}), downloads.checkPlugins()]);
      downloads.restore(journal);
      picks = undefined;
      if (!alive) return;
      loaded = true;
      await show(entry(section, journal), !!section && !['language', 'video'].includes(section));
    } catch { problem = 'Could not load your choices. Try again or return to Projects.'; }
  }
  $effect(() => {
    if (!owner || !loaded) return;
    const profile = taste.profile, draft = taste.draft;
    untrack(() => void downloads.plan(profile, draft));
  });
  $effect(() => {
    // A manual install in the expanded settings also changes which plugins are ready.
    const revision = tools.revision;
    if (revision && untrack(() => loaded && !downloads.installingPlugins)) void downloads.checkPlugins();
  });
  const callerTitle = document.title;
  $effect(() => { document.title = current.label + ' · Set up Rushes'; });

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    const behind = document.querySelector('.app');
    behind?.setAttribute('inert', '');
    sheet.focus();
    void load();
    return () => {
      alive = false;
      if (document.title.endsWith(' · Set up Rushes')) document.title = callerTitle;
      behind?.removeAttribute('inert');
      if (opener?.isConnected) requestAnimationFrame(() => opener.focus());
    };
  });

  async function show(next: Step, editing = false) {
    reverse = steps.findIndex(s => s.id === next) < at;
    step = next;
    otherTools = false;
    change = editing;
    problem = '';
    await tick();
    if (!alive) return;
    body.scrollTop = 0;
    title?.focus({ preventScroll: true });
  }

  async function persist(patch: Omit<SetupPatch, 'revision'>) {
    const saved = await app.client.saveSetup({ revision: journal.revision ?? 0, ...patch });
    journal = { ...journal, ...saved };
    app.setupPending = !journal.done;
  }

  async function attempt(fn: () => Promise<void>) {
    if (busy) return;
    busy = true;
    problem = '';
    try { await fn(); }
    catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        const latest = await app.client.setup().catch(() => null);
        if (latest) {
          journal = latest;
          await taste.load(journal.defaults ?? {});
          downloads.restore(journal);
          picks = undefined;
          await Promise.all([devices(), downloads.checkPlugins()]);
        }
        problem = 'Setup changed in another window. Check the choices and try again.';
      } else problem = e instanceof Error ? e.message : 'Could not save your choice. Please try again.';
    } finally { busy = false; }
  }

  function leave(showCaller?: () => void, skip = false, complete = false) {
    return attempt(async () => {
      if (owner && loaded && !journal.unreadable) {
        const finish = step === 'video' && (complete || !!showCaller) && !skip;
        await persist({ step, leave: true, finish, choices: finish ? { video: 'saved' } : skip ? { [step]: 'deferred' } : {} });
      }
      app.closeSetup();
      showCaller?.();
    });
  }

  async function next(all = false, skip = false) {
    if (step === 'video' && !skip) {
      if (waitingFiles.length) video?.choose();
      else await leave(undefined, false, true);
      return;
    }
    if (skip && (step === 'language' || step === 'video')) return leave(undefined, true);
    const target = all ? 'video' : steps[at + 1].id;
    const approve = (!all || !postponed) && !skip && (all || step === 'speech');
    const selection = approve ? downloads.approval(!all) : [];
    // Capture only the choices shown before saving the profile or starting any installs.
    const accepted = extras;
    await attempt(async () => {
      const choices: SetupPatch['choices'] = {};
      const defaults: SetupPatch['defaults'] = {};
      if (all) {
        // A quick press may beat the encoder check. Let it finish without sending the person back through Computers.
        if (!hw || checkingFolder) await Promise.race([checks, new Promise(resolve => setTimeout(resolve, 5000))]);
        for (const s of steps.slice(0, -1)) {
          if (!journal.choices?.[s.id] || journal.choices[s.id]?.state === 'saved') choices[s.id] = 'saved';
        }
        choices.language = 'saved';
        if (picks !== undefined) choices.extras = 'saved';
        if (blocked) choices.projects = 'deferred';
        if (!hw || failed || hw.gpu.missing) choices.computers = 'deferred';
      } else choices[step] = skip ? 'deferred' : 'saved';
      // Preserve previous selections if Rushes couldn't check the inventory.
      if (choices.extras === 'saved' && !accepted.rows.length) delete choices.extras;
      if (approve && (!app.caps.local_models || !downloads.advice || (!downloads.rows.selected.length && downloads.rows.blocked.length))) choices.speech = 'deferred';
      if (choices.computers === 'saved' && hw && JSON.stringify(currentChoice(hw)) !== JSON.stringify(choice)) {
        hw = await app.client.chooseHardware(choiceBody(hw, choice));
      }
      if (choices.language === 'saved') defaults.language = taste.language;
      if (choices.projects === 'saved') defaults.review = taste.review;
      if (choices.taste === 'saved') {
        if (await taste.save() === false) choices.taste = 'deferred';
        else { defaults.profile = taste.profile; defaults.subtitles = taste.subtitles; }
      }

      if (choices.privacy === 'saved' && updates.able && auto !== updates.auto) {
        const wanted = auto;
        await updates.setAuto(wanted);
        if (updates.auto !== wanted) throw new Error('Could not save update checks. Try again or skip this step.');
      }
      if (!all && choices.privacy === 'saved' && privacy?.collecting && (reports !== privacy.enabled || privacy.notice_due)) {
        privacy = await app.client.setTelemetry({ enabled: reports, seen: true });
      }
      if (!skip && step === 'projects' && blocked) throw new Error('Check the folder or skip this step for now.');
      await persist({
        step: target, choices, defaults, source: all ? 'suggestion' : 'person',
        ...(approve && !journal.writer && !changedAI ? { builtin_writer: true } : {}),
        ...(choices.extras === 'saved' ? { features: accepted.ids } : {}),
        ...(approve && choices.speech === 'saved' ? downloads.references(selection) : {}),
      });
      if (choices.projects === 'saved') taste.saveReview();
      if (choices.extras) picks = undefined;
      if (approve) void downloads.start(selection, taste.profile);
      else if (step === 'speech' || all) downloads.defer();
      if (choices.extras === 'saved') void downloads.installPlugins(accepted.pending);
      await show(target);
    });
  }
  function back() { if (at === 0) void leave(); else void show(steps[at - 1].id); }
  function suggest() {
    if (step === 'language') taste.language = 'auto';
    if (step === 'computers' && hw) choice = { ...currentChoice(hw), gpu: hw.gpu.available, reserve: 'run' };
    if (step === 'projects') taste.review = 'guided';
    if (step === 'taste') taste.reset();
    if (step === 'speech') { downloads.skipped = []; downloads.picks = {}; void downloads.refresh(); }
    if (step === 'extras') picks = planPlugins(downloads.plugins, undefined, storage, modelSpace, downloads.connection).ids;
    if (step === 'privacy') { reports = false; automatic = true; }
    void show(step);
  }
  function holdFiles(e: DragEvent) {
    e.preventDefault();
    if (!owner || !own || adding || !e.dataTransfer?.files.length) return;
    const files = [...e.dataTransfer.files];
    problem = files.map(refusedFile).filter(Boolean).join(' ');
    if (!problem) waitingFiles = files;
  }
  function key(e: KeyboardEvent) {
    e.stopPropagation();
    if (adding || e.defaultPrevented) return;
    const inner = (e.target as HTMLElement).closest('[role="dialog"]');
    if (inner && inner !== sheet) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      const nested = (e.target as HTMLElement).closest('details[open]');
      if (nested) { nested.removeAttribute('open'); nested.querySelector('summary')?.focus(); }
      else if (change) void show(step);
      else void leave();
    }
    if (e.key === 'Enter' && (e.target === title || e.target === sheet) && owner && loaded && !disabled && !e.repeat) {
      e.preventDefault();
      void next();
    }
    if (e.key !== 'Tab') return;
    const all = [...sheet.querySelectorAll<HTMLElement>('button, [href], input, select, textarea, summary, video[controls], [tabindex="0"]')]
      .filter(el => !el.matches(':disabled') && el.tabIndex >= 0 && el.getClientRects().length && !el.closest('[inert]'));
    const here = document.activeElement;
    if (e.shiftKey && (here === all[0] || here === sheet || here === title)) { e.preventDefault(); all.at(-1)?.focus(); }
    else if (!e.shiftKey && here === all.at(-1)) { e.preventDefault(); all[0]?.focus(); }
  }
</script>

<div class="sheet setup-dark" role="dialog" tabindex="-1" aria-modal="true" aria-label="Set up Rushes" bind:this={sheet} onkeydown={key}
  ondragover={e => e.preventDefault()} ondrop={holdFiles}>
  <div class="top" inert={adding}>
    <h1><Wordmark height={20} /><span class="sr-only">Set up Rushes</span></h1>
    {#if owner}
      <nav aria-label="Setup steps">
        <ol>
          {#each steps as s, i (s.id)}
            {@const state = journal.choices?.[s.id]?.state}
            <li aria-current={s.id === step ? 'step' : undefined} class:saved={state === 'saved'}>
              <button disabled={busy || !loaded} onclick={() => show(s.id)} aria-label={`${i+1}. ${s.label}${state === 'saved' ? ', saved' : state ? ', left for later' : ''}`}>
                <span>{s.label}</span>
              </button>
            </li>
          {/each}
        </ol>
      </nav>
      <span class="mobile">{at + 1} of {steps.length}</span>
    {/if}
    <button class="btn ghost quit" disabled={busy} onclick={() => leave()}>Finish later</button>
  </div>

  <div class="body" bind:this={body}>
    {#key step}
    <section class="page" class:reverse class:change class:wide={!change && (step === 'extras' || step === 'taste')}
      class:welcome={step === 'language'} class:ending={step === 'video'}>
      {#if !loaded}
        {#if !problem}<p role="status">Reading your choices…</p>{:else}<button class="btn" onclick={load}>Try again</button>{/if}
      {:else if !owner}
        <h2>Set up on the host computer</h2><p class="lede">Open Help there and choose Run setup again. You can still work on projects here.</p>
      {:else}
        {#if journal.unreadable}<p role="alert">The setup file could not be read. Check the file beside your settings before saving.</p>{/if}
        <header inert={adding}>
          <h2 tabindex="-1" bind:this={title} aria-label={`Step ${at+1} of ${steps.length}. ${current.question}`}>{current.question}</h2>
          {#if reasons[step]}<p class="lede">{reasons[step]}</p>{/if}
          {#if waitingFiles.length}
            <p class="note" role="status">{waitingFiles.length === 1 ? waitingFiles[0].name : waitingFiles.length + ' recordings'} · Waiting here until you open {waitingFiles.length === 1 ? 'it' : 'them'}.
              <button class="btn ghost sm" onclick={() => waitingFiles = []}>Remove</button>
            </p>
          {/if}
        </header>
        {#if step === 'language'}
          <div class="summary">
            <div class="picture"><Interview name={taste.chosen} facts={taste.facts} controls /></div>
            <div class="suggestion">
              <h3>Suggested for your computer</h3>
              <p><Icon name="film" size={20} /><span>{choice.worker ? 'Use your paired computer for the edit.' : 'Edit on this computer.'}</span></p>
              <p><Icon name="text" size={20} /><span>{taste.subtitles === 'off' ? 'Leave captions off.' : taste.subtitles === 'shorts' ? 'Add captions to Shorts.' : 'Add captions as you speak.'}</span></p>
              <p><Icon name="sound" size={20} /><span>{taste.chosen === 'talking-head' && taste.options.answers.pacing === 'natural' ? 'Keep natural pauses.' : 'Use the pace of your chosen taste.'}</span></p>
              <p><Icon name="lock" size={20} /><span>{local ? 'Your recordings stay on this computer.' : 'Your chosen services or computers may receive parts of a recording.'}</span></p>
              {#if workers.length}<small>Paired with {workers.map(w => w.name).join(', ')}.</small>{/if}
              {#if blocked && !checkingFolder}<small>Check the projects folder before adding a recording.</small>{/if}
              {#if postponed}<small>Speech downloads are left for later.</small>{/if}
              <PluginExamples summary plan={extras} onchange={ids => picks = ids} {disabled} />
              <div class="estimate" role="status">
                {#if downloads.checking}<span>Checking the download size…</span>
                {:else}
                  <span><Icon name="download" />{total ? amount(total) + ' to download' : downloads.rows.blocked.length ? 'Try the example offline' : 'No download needed'}</span>
                  {#if total}<span><Icon name="clock" />{downloads.estimateWith(extras.bytes, !postponed)}</span>{/if}
                {/if}
              </div>
              {#if downloads.offline}<small>You’re offline. Built-in tools are ready.</small>{/if}
              {#if !change && !postponed && !downloads.checking}<Downloads summary />{/if}
            </div>
          </div>
          <div class="language">
            <label><Icon name="globe" size={18} />Spoken language
              <select class="input" bind:value={taste.language} aria-label="Spoken language">
                {#each languages as [code, name]}<option value={code} lang={code}>{name}</option>{/each}
              </select>
            </label>
            {#if updates.able && auto}<small>Checks for updates. Installs only when you click.</small>{/if}
          </div>
          {#if change}
            <p class="note">Menus are in English. If the language is unclear, choose it on the storyboard. Automatic word cuts work in English.</p>
            {#if app.caps.local_models}<Downloads speech />{/if}
            <Appearance />
            <details><summary>Keyboard shortcuts</summary><Shortcuts /></details>
          {/if}
        {:else if step === 'computers'}
          {#if hw}
            <div class="machines">
              <Computer name="This computer" description={gpu ? 'Your graphics card can speed up cuts and exports.' : 'Your processor can cut, caption and export your videos.'} />
              {#each workers as w (w.id)}
                <Computer paired name={w.name || w.machine || 'Other computer'}
                  description={w.state === 'ok' ? 'Available to help with the edit.' : w.state === 'busy' ? 'Busy with another job.' : w.state === 'update' ? 'Needs an update before it can help.' : w.state === 'missing' ? 'Offline for now.' : 'Turned off.'} />
              {/each}
            </div>
            <details class="specs">
              <summary>Details</summary>
              <p>{hw.cpu.name || hw.name || 'This computer'} · {hw.cpu.cores} threads{storage?.ram ? ', ' + storage.ram + ' GB of memory' : ''}{root ? ', ' + bytes(root.free) + ' free' : ''}</p>
              {#if gpu}<p>{gpu.name}</p>{/if}
            </details>
          {:else if failed}<p role="alert">Could not check this computer.</p><button class="btn" onclick={devices}>Try again</button>
          {:else}<p role="status">Checking this computer…</p>{/if}
          {#if change && hw && (hw.gpus.length || hw.worker || !app.caps.workers)}<HardwareChoice setup {hw} bind:choice pairs={!!app.caps.workers} />{/if}
          {#if app.caps.workers}<Mesh address={hw?.address} bind:workers bind:adding refresh={() => { void devices(); void downloads.refresh(); }} />{/if}
          <ManagedInstalls />
          {#if change && app.caps.doctor}<details open><summary>Video tools</summary><DoctorCheck auto /></details>{/if}
        {:else if step === 'projects'}
          <ProjectFolder path={root?.path ?? (checkingFolder ? 'Checking…' : 'Check the folder')} free={root?.ok ? bytes(root.free) : ''} />
          <p class="review">{taste.review === 'guided' ? 'You’ll review the storyboard before Rushes finishes the edit.' : taste.review === 'hands-on' ? 'Rushes will ask for your approval after each step.' : 'Rushes will finish the edit without stopping.'}</p>
          {#if blocked && !checkingFolder}<p role="alert">Check free space and write access. You can skip this step.</p>{/if}
          {#if change || blocked}
            {#if folderKey}<button class="btn" onclick={() => location.assign('/desktop/setup/folder?key=' + encodeURIComponent(folderKey))}>Choose folder…</button>
            {:else}<p class="note">The computer running Rushes sets this folder. Files you choose in a browser are copied here.</p>{/if}
            <details open={blocked}><summary>Storage checks</summary>
              {#each storage?.disks ?? [] as d}<p class="note">{d.label} · {d.path} · {d.ok ? bytes(d.free) + ' free' : 'Cannot write here'}</p>{/each}
              <button class="btn sm" disabled={checkingFolder} onclick={checkFolder}>Check again</button>
            </details>
            <label class="answer"><span>Review</span><select class="input" bind:value={taste.review}>
              <option value="hands-off">Finish without stopping</option><option value="guided">Let me review the storyboard</option><option value="hands-on">Ask me after every step</option>
            </select></label>
            {#if app.caps.imports}
              <details><summary>Google Drive and Dropbox</summary>
                <p class="note">Choose Import in a new project. Allow the browser to open the file picker. Only selected files are copied to this computer. Check their size before you start.</p>
              </details>
            {/if}
          {/if}
          {#if app.caps.hub && hub.state?.enabled && !hub.elsewhere}
            <details class="signin" open={hub.signing || change}>
              <summary>{hub.signedIn ? 'Your account' : 'Sign in for saved tastes'}</summary>
              {#if hub.signedIn}
                <p class="note">Your projects stay here. You choose which tastes to keep.</p>
                {#if hub.webSaves}<button class="btn sm" disabled={hub.fetching} onclick={() => hub.readLibrary('saved')}>Load saved tastes</button>
                  {#if hub.libraryError}<p role="alert">{hub.libraryError}</p>{:else if hub.library}<p role="status">Choose a saved taste in the next step.</p>{/if}
                {/if}
                <button class="btn ghost sm" onclick={() => hub.signOut()}>Sign out</button>
              {:else}<SignIn plain aside why="No account needed to edit. Sign in to load tastes you saved online." />{/if}
            </details>
          {/if}
        {:else if step === 'taste'}
          <Taste {change} />
        {:else if step === 'speech'}
          <div class="panel">
            <SpeechExample />
            <p class="review">{taste.language === 'auto' ? 'Rushes will listen for the language in each recording.' : 'Rushes will listen for ' + spoken + '.'}</p>
            <p class="review">
              {#if writer === 'Built-in writing'}Titles and descriptions are written on this computer.
              {:else}Writing service · <ProductLogo id={writerLogo} size={16} inline />{writer}{/if}
            </p>
            {#if app.caps.local_models}<Downloads speech />
            {:else}<p class="note">Use the example transcript here. You can get speech tools on the computer running Rushes.</p>{/if}
          </div>
          {#if change}
            {#if app.caps.local_models}<LocalModels profile={taste.profile} highlight={app.repairJob} setup />{/if}
            {#if app.caps.ai_services}
              <details><summary>Writing services and spending limits</summary><AiChoice setup onchange={data => {
                ai = serviceGroups(data).current;
                if (data.provider !== 'auto' || journal.writer) changedAI = true;
              }} /></details>
            {/if}
          {/if}
        {:else if step === 'extras'}
          <div class:manage={change}>
            <PluginExamples summary={change} plan={extras} onchange={ids => picks = ids} {disabled} />
          </div>
          {#if change}
            <PluginSettings oninventory={data => downloads.acceptPlugins(data)} onupdates={() => show('privacy', true)} />
            <details bind:open={otherTools}>
              <summary>Sound, pictures and more</summary>
              {#if otherTools}<OptionalTools />{/if}
            </details>
          {/if}
        {:else if step === 'privacy'}
          <div class="panel permissions">
            {#if updates.able}
              <div class="permission">
                <Icon name="rerun" size={22} />
                <div><strong id="check-updates">Check for updates automatically</strong>
                  <p>Rushes waits for your approval before installing an update.</p></div>
                <button class="switch" role="switch" aria-labelledby="check-updates" aria-checked={auto} onclick={() => automatic = !auto}></button>
              </div>
            {/if}
            {#if privacy?.collecting}
              <UsageReports setup review bind:on={reports} />
            {:else if privacy}
              <div class="permission">
                <Icon name="gauge" size={22} />
                <div><strong>Usage reports</strong><p>Rushes sends no reports about your edits.</p></div>
              </div>
            {/if}
            <div class="permission">
              <Icon name="lock" size={22} />
              <div><strong>Check for private details</strong><p>Rushes looks for passwords, phone numbers and email addresses in your speech.</p></div>
            </div>
          </div>
          {#if change}
            <p class="note">Downloads contact their publishers. Sign-in and saved tastes use the Rushes website.</p>
            {#if updates.shown}<details><summary>Update details</summary><UpdateSettings setup /></details>{/if}
            {#if privacy && !privacy.collecting}
              <details><summary>Usage reports</summary><UsageReports setup review bind:on={reports} /></details>
            {/if}
            <Privacy />
            <details><summary>Notices</summary><NoticeSettings /></details>
          {/if}
        {:else}
          <FirstVideo bind:this={video} {waitingFiles} {journal} {features} {blocked} {own} {leave} repair={s => show(s, true)} />
        {/if}
        {#if step !== 'video'}
          <div class="controls" inert={adding}>
            <button class="btn ghost" aria-expanded={change} onclick={() => show(step, !change)}><Icon name="sliders" />{change ? 'Hide choices' : 'Change'}</button>
            {#if change}<button class="btn ghost" onclick={suggest}>Use suggestion</button>{/if}
          </div>
        {/if}
      {/if}
    </section>
    {/key}
  </div>
  <div class="bottom" inert={adding}>
    {#if problem}
      <div class="problem"><span role="alert">{problem}</span>
        <button class="btn ghost sm" onclick={() => app.closeSetup()}>Leave without saving</button>
      </div>
    {/if}
    {#if owner}<Downloads />{/if}
    <footer>
      <button class="btn ghost back" disabled={busy} onclick={back}><Icon name="back" />Back</button>
      {#if loaded && owner}
        <button class="btn ghost" disabled={busy} onclick={() => next(false, true)}>Skip for now</button>
        {#if step === 'language'}<button class="btn walk" disabled={busy} onclick={() => next()}>Step by step</button>{/if}
        <button class="btn primary" {disabled} onclick={() => next(step === 'language')}>{busy ? 'Saving…' : action}</button>
      {/if}
    </footer>
  </div>
</div>

<style>
  .sheet {
    --fs-micro: 0.8125rem; --fs-sm: 0.875rem; --fs-md: 1rem; --fs-lg: 1.0625rem;
    --fs-xl: 1.1875rem; --fs-2xl: 1.375rem; --fs-3xl: 2rem;
    --lh-micro: 1.35; --lh-sm: 1.45; --lh-md: 1.5; --lh-lg: 1.35;
    --h-md: 40px; --h-sm: 36px; --h-xs: 32px;
    --gutter: clamp(20px, 4vw, 64px);
    position: fixed; z-index: 71; inset: 0; height: 100dvh; display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto; grid-template-columns: minmax(0, 1fr);
    background: var(--c-bg); color: var(--c-text); font-size: var(--fs-md); line-height: var(--lh-md);
    outline: none; overflow-wrap: anywhere;
  }
  .top { display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; padding: var(--s-8) var(--gutter) var(--s-5); }
  h1 { display: flex; }
  .quit { grid-column: 3; justify-self: end; font-size: var(--fs-sm); }
  ol { display: flex; align-items: center; gap: var(--s-3); padding: 0; margin: 0; list-style: none; }
  li { flex: 1 0 auto; }
  li button {
    display: flex; flex-direction: column; justify-content: center; gap: var(--s-5);
    min-height: var(--h-touch); width: 100%; padding: 0; border: none;
    color: var(--c-faint); background: transparent; font-size: var(--fs-micro); cursor: pointer;
  }
  li button span { padding-inline: var(--s-4); }
  li button::after { content: ''; height: 3px; width: 100%; background: var(--c-line); border-radius: var(--r-sm); }
  li.saved button::after { background: var(--c-line-strong); }
  li button:hover, li[aria-current] button { color: var(--c-text); }
  li button:hover::after { background: var(--c-muted); }
  li[aria-current] button::after { background: var(--c-you); }
  .mobile { display: none; }
  .body { min-height: 0; overflow: auto; overscroll-behavior: contain; display: flex; flex-direction: column; padding: var(--s-7) var(--gutter); }
  .page { flex: none; width: min(100%, 660px); margin: auto; --slide: 28px; }
  .page.reverse { --slide: -28px; }
  .page.welcome { width: min(100%, 862px); }
  .page.wide { width: min(100%, 1080px); }
  .page.ending { width: min(100%, 660px, 73dvh); }
  @media (prefers-reduced-motion: no-preference) {
    :global(:root:not([data-motion='reduce'])) .page { animation: glide var(--m-panel) var(--ease) both; }
  }
  @keyframes glide { from { transform: translateX(var(--slide)); opacity: 0; } to { transform: translateX(0); opacity: 1; } }
  header { text-align: center; margin-bottom: var(--s-9); }
  .ending header { margin-bottom: var(--s-6); }
  h2 { font-size: var(--fs-3xl); line-height: 1.15; font-weight: 620; letter-spacing: -0.028em; outline: none; }
  .lede, .note { color: var(--c-muted); margin-top: var(--s-5); }
  .lede { text-wrap: balance; max-width: 60ch; margin-inline: auto; }
  .controls { display: flex; flex-wrap: wrap; justify-content: center; gap: var(--s-4); margin-top: var(--s-6); color: var(--c-muted); }
  .controls .btn { font-size: var(--fs-sm); }
  .panel, .summary { background: var(--c-surface); border-radius: var(--r-lg); border: 1px solid var(--c-line); }
  .panel { padding: var(--s-8) var(--s-9); }
  .manage { width: min(100%, 460px); margin: 0 auto var(--s-8); }
  .summary { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr); padding: var(--s-5); gap: var(--s-9); }
  .picture { container-type: size; border-radius: var(--r-md); min-height: 288px; display: grid; grid-template-rows: minmax(0, 1fr); }
  .suggestion { align-self: center; padding: var(--s-7) var(--s-5) var(--s-7) 0; }
  .suggestion h3 { font-size: var(--fs-2xl); line-height: 1.22; letter-spacing: -0.018em; margin-bottom: var(--s-7); }
  .suggestion p { display: flex; align-items: center; gap: var(--s-5); margin-top: var(--s-4); }
  .suggestion :global(svg) { flex: none; color: var(--c-muted); }
  small { display: block; color: var(--c-muted); margin-top: var(--s-4); }
  .estimate { display: flex; flex-wrap: wrap; gap: var(--s-4) var(--s-6); font-size: var(--fs-sm); margin-top: var(--s-7); padding-top: var(--s-6); border-top: 1px solid var(--c-line); color: var(--c-muted); }
  .estimate span, .language label { display: flex; align-items: center; gap: var(--s-4); }
  .language { margin-top: var(--s-8); text-align: center; }
  .language label { justify-content: center; flex-wrap: wrap; }
  .language select { margin-inline-start: var(--s-4); }
  .machines { display: flex; flex-wrap: wrap; gap: var(--s-7); justify-content: center; }
  .specs, .review, .signin:not([open]) { text-align: center; }
  .signin[open] { padding: var(--s-6); border: 1px solid var(--c-line); border-radius: var(--r-lg); }
  .signin[open] summary { margin-bottom: var(--s-3); }
  .specs p { color: var(--c-muted); }
  details { margin-top: var(--s-5); color: var(--c-muted); }
  summary { min-height: var(--h-sm); align-content: center; cursor: pointer; font-size: var(--fs-sm); font-weight: 500; color: var(--c-text); }
  .answer, .permission { display: flex; align-items: center; gap: var(--s-6); padding-block: var(--s-6); }
  .answer { flex-wrap: wrap; justify-content: space-between; }
  .answer select { max-width: 100%; }
  .review { color: var(--c-muted); }
  .permissions { padding-block: var(--s-2); }
  .permission { padding-block: var(--s-7); }
  .permission + .permission { border-top: 1px solid var(--c-line); }
  .permission :global(svg) { flex: none; color: var(--c-muted); }
  .permission p { color: var(--c-muted); margin-top: var(--s-2); }
  .permission button { margin-left: auto; }
  .problem, [role="alert"] { color: var(--c-warning); }
  .problem { padding-bottom: var(--s-3); }
  .bottom { justify-self: center; width: min(100%, 960px); padding: 0 var(--s-8) clamp(24px, 5dvh, 64px); max-height: 40dvh; overflow: auto; }
  footer { display: flex; align-items: center; gap: var(--s-5); padding-top: var(--s-7); border-top: 1px solid var(--c-line); }
  footer .btn { min-height: var(--h-touch); padding-inline: var(--s-7); border-radius: var(--r-md); }
  .back { margin-inline-end: auto; }
  .ghost { color: var(--c-muted); }
  .ghost:hover { color: var(--c-text); }
  @media (min-width: 1640px) and (min-height: 980px) {
    .page.welcome { width: 948px; }
    .page.wide { width: 1216px; }
    .page.ending { width: 740px; }
    .suggestion { padding-block: var(--s-9); }
    header { margin-bottom: var(--s-10); }
    .panel { padding-inline: var(--s-10); }
    .bottom { width: 1040px; }
  }
  @media (max-width: 1230px) {
    .top { grid-template-columns: 1fr auto 1fr; padding-top: var(--s-6); padding-bottom: 0; }
    nav { grid-area: 2 / 1 / 3 / 4; justify-self: center; }
    .mobile { display: block; font-size: var(--fs-sm); color: var(--c-muted); }
  }
  @media (max-width: 850px) {
    nav { width: 100%; }
    li button span { display: none; }
    .summary { gap: var(--s-6); }
    .estimate { gap: var(--s-3); }
  }
  @media (max-width: 720px) {
    .sheet { --fs-3xl: 1.75rem; }
    .top { padding-top: var(--s-4); }
    .quit { padding-inline: var(--s-3); }
    .body { padding-block: 0 var(--s-4); }
    header { margin-bottom: var(--s-7); }
    .summary { grid-template-columns: minmax(0, 1fr); gap: var(--s-5); }
    .change .picture, .change .suggestion :is(h3, p), .change .machines { display: none; }
    .welcome header { margin-bottom: var(--s-5); }
    .picture { height: clamp(112px, 13dvh, 206px); min-height: 0; }
    .suggestion { padding: 0 var(--s-3) var(--s-2); }
    .suggestion h3 { font-size: var(--fs-xl); margin-bottom: var(--s-4); }
    .suggestion p { gap: var(--s-4); margin-top: var(--s-2); }
    .suggestion :global(svg) { width: 16px; }
    .estimate { justify-content: space-between; font-size: var(--fs-micro); margin-top: var(--s-4); padding-top: var(--s-4); }
    .estimate span { gap: var(--s-2); }
    .language { margin-top: var(--s-4); }
    .language small { font-size: var(--fs-micro); margin-top: var(--s-2); }
    .language label, .language select { gap: var(--s-2); font-size: var(--fs-sm); }
    .language label :global(svg) { display: none; }
    .controls { margin-top: var(--s-2); }
    .panel { padding: var(--s-6); }
    .panel.permissions { padding-block: var(--s-2); }
    .permission { gap: var(--s-5); }
    .permission :global(svg) { display: none; }
    .bottom { padding: 0 var(--gutter) max(env(safe-area-inset-bottom), var(--s-5)); }
    footer { flex-wrap: wrap; gap: var(--s-3); padding-top: var(--s-4); }
    footer .btn { padding-inline: var(--s-4); font-size: var(--fs-sm); }
    footer .primary { width: 100%; font-size: var(--fs-md); }
    .body :global(.set-row) { flex-wrap: wrap; gap: var(--s-3); }
  }
</style>
