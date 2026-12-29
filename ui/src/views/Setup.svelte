<script lang="ts">
  import { onMount, tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { entry, languages, steps, type FirstSetup, type SetupPatch, type SetupStorage, type Step } from '../lib/firstSetup';
  import { choiceBody, currentChoice } from '../lib/setup';
  import { downloads } from '../lib/setupDownloads.svelte';
  import { setupTaste as taste } from '../lib/setupTaste.svelte';
  import { hub } from '../lib/hub.svelte';
  import { updates } from '../lib/updates.svelte';
  import { tools } from '../lib/tools.svelte';
  import { refusedFile } from '../lib/uploads.svelte';
  import { bytes } from '../lib/noticeModel';
  import type { Hardware, HardwareChoice as Choice, PairedWorker, Plugin, TelemetryStatus } from '../lib/types';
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
  import Shortcuts from '../components/Shortcuts.svelte';
  import UpdateSettings from '../components/UpdateSettings.svelte';
  import UsageReports from '../components/UsageReports.svelte';
  import SignIn from '../components/styles/SignIn.svelte';
  import Privacy from '../components/setup/Privacy.svelte';
  import Mesh from '../components/setup/Mesh.svelte';
  import Downloads from '../components/setup/Downloads.svelte';
  import FirstVideo from '../components/setup/FirstVideo.svelte';
  import TasteFrame from '../components/setup/TasteFrame.svelte';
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
  let plugins = $state.raw<Plugin[]>([]);
  let features = $state<string[]>([]);
  let privacy = $state.raw<TelemetryStatus>();
  let reports = $state(false);
  let ai = $state<string | null>(null);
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
  const gpu = $derived(hw?.gpu.chosen && hw.gpu.available && !hw.gpu.missing ? hw.gpus.find(g => g.usable) : undefined);
  const postponed = $derived(journal.choices?.speech && journal.choices.speech.state !== 'saved');
  const spoken = $derived(languages.find(([code]) => taste.language === code)?.[1] ?? taste.language);
  const writer = $derived(ai || (journal.writer && journal.writer !== 'none' ? journal.writer : 'Built-in writing'));
  const updateLine = $derived(updates.auto ? updates.byApp ? 'App every six hours · Parts daily' : 'Daily checks' : 'Manual checks');
  const speechAction = $derived(!downloads.rows.selected.length && downloads.rows.blocked.length ? 'Continue with the example' : downloads.count && !downloads.offline
    ? `Get ${downloads.count} ${downloads.count === 1 ? 'tool' : 'tools'} · ${downloads.size}` : 'Use these tools');
  const action = $derived(step === 'video' && !own ? app.caps.example ? 'Try the example' : 'Open Projects'
    : step === 'video' && waitingFiles.length ? 'Open recording' : step === 'speech' ? speechAction : step === 'extras' && features.length ? 'Continue' : current.action);
  const reasons = $derived({
    language: 'Rushes can listen to each recording so your captions match what you say.',
    computers: gpu ? 'Your graphics card can speed up the edit while your recordings stay here.' : 'Your processor can do the edit. It will take longer.',
    projects: 'Keep each recording and its finished video together so you can find them later.',
    taste: 'A natural pace and clear captions make it easy to follow without sound.',
    speech: !downloads.rows.selected.length && downloads.rows.blocked.length
      ? 'You can try the example with its transcript while speech tools are missing.'
      : 'Get these tools once so you can edit offline.',
    extras: 'Built-in tools can cut your video and add captions without plugins.',
    privacy: 'With reports off, details about your edits stay here.',
    video: 'Start with one recording so you can review the cut before exporting.',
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
      checks = Promise.all([devices(), checkFolder()]);
      if (app.caps.workers) void app.client.pairedWorkers().then(data => workers = data.workers).catch(() => undefined);
      if (app.caps.telemetry) void app.client.telemetry().then(data => {
        privacy = data; reports = data.sending;
      }).catch(() => undefined);
      if (app.caps.hub) void hub.load();
      void app.client.plugins().then(data => plugins = data.plugins).catch(() => undefined);
      await taste.load(journal.defaults ?? {});
      downloads.restore(journal);
      features = journal.features ?? [];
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
    const id = tools.plugin?.id;
    if (id && step === 'extras' && tools.busy && !features.includes(id)) features = [...features, id];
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
    step = next;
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
          features = journal.features ?? [];
          await devices();
        }
        problem = 'Setup changed in another window. Check the choices and try again.';
      } else problem = e instanceof Error ? e.message : 'Could not save your choice. Please try again.';
    } finally { busy = false; }
  }

  function leave(showCaller?: () => void, skip = false) {
    return attempt(async () => {
      if (owner && loaded && !journal.unreadable) {
        const finish = step === 'video' && !!showCaller && !skip;
        await persist({ step, leave: true, finish, choices: finish ? { video: 'saved' } : skip ? { [step]: 'deferred' } : {} });
      }
      app.closeSetup();
      showCaller?.();
    });
  }

  async function next(all = false, skip = false) {
    if (step === 'video' && !skip) { video?.choose(); return; }
    if (skip && (step === 'language' || step === 'video')) return leave(undefined, true);
    const target = all ? 'video' : steps[at + 1].id;
    const approve = (!all || !postponed) && !skip && (all || step === 'speech');
    const selection = approve ? downloads.approval(!all) : [];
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
        if (blocked) choices.projects = 'deferred';
        if (!hw || failed || hw.gpu.missing) choices.computers = 'deferred';
      } else choices[step] = skip ? 'deferred' : 'saved';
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

      if (!all && choices.privacy === 'saved' && privacy?.collecting && (reports !== privacy.enabled || privacy.notice_due)) {
        privacy = await app.client.setTelemetry({ enabled: reports, seen: true });
      }
      if (!skip && step === 'projects' && blocked) throw new Error('Check the folder or skip this step for now.');
      await persist({
        step: target, choices, defaults, source: all ? 'suggestion' : 'person',
        ...(approve && !journal.writer && !changedAI ? { builtin_writer: true } : {}),
        ...(choices.extras === 'saved' ? { features } : {}),
        ...(approve && choices.speech === 'saved' ? downloads.references(selection) : {}),
      });
      if (choices.projects === 'saved') taste.saveReview();
      if (choices.extras === 'deferred') features = [];
      if (approve) void downloads.start(selection, taste.profile);
      else if (step === 'speech' || all) downloads.defer();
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
    if (step === 'extras') features = [];
    if (step === 'privacy') reports = false;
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
    if (e.key !== 'Tab') return;
    const all = [...sheet.querySelectorAll<HTMLElement>('button, [href], input, select, textarea, summary, video[controls], [tabindex="0"]')]
      .filter(el => !el.matches(':disabled') && el.tabIndex >= 0 && el.getClientRects().length && !el.closest('[inert]'));
    const here = document.activeElement;
    if (e.shiftKey && (here === all[0] || here === sheet || here === title)) { e.preventDefault(); all.at(-1)?.focus(); }
    else if (!e.shiftKey && here === all.at(-1)) { e.preventDefault(); all[0]?.focus(); }
  }
</script>

{#snippet row(icon: string, label: string, value: string)}
  <div class="answer"><Icon name={icon} /><span>{label}</span><strong dir="auto">{value}</strong></div>
{/snippet}

<div class="smoke scrim" role="presentation"></div>
<div class="sheet dialog" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="setup-name" bind:this={sheet} onkeydown={key}
  ondragover={e => e.preventDefault()} ondrop={holdFiles}>
  <aside inert={adding}>
    <h1 id="setup-name">Set up Rushes</h1>
    {#if owner}
      <nav aria-label="Setup steps">
        <ol>
          {#each steps as s, i (s.id)}
            {@const decision = journal.choices?.[s.id]?.state}
            <li aria-current={s.id === step ? 'step' : undefined}>
              <button disabled={busy || !loaded} onclick={() => show(s.id)}>
                <span class="num">{#if decision === 'saved'}<Icon name="check" size={13} /><span class="sr-only">Saved</span>{:else if decision}–<span class="sr-only">Deferred</span>{:else}{i+1}{/if}</span>
                {s.label}
              </button>
            </li>
          {/each}
        </ol>
      </nav>
      <select class="input compact" aria-label="Setup step" value={step} disabled={busy} onchange={e => show(e.currentTarget.value as Step)}>
        {#each steps as s, i}<option value={s.id}>{i + 1} / 8 · {s.label}</option>{/each}
      </select>
    {/if}
    <button class="btn ghost quit" disabled={busy} onclick={() => leave()} aria-label="Finish later"><Icon name="x" /><span>Finish later</span></button>
  </aside>

  <section class="pane">
    <div class="body" bind:this={body}>
      {#if !loaded}
        {#if !problem}<p role="status">Reading your choices…</p>{:else}<button class="btn" onclick={load}>Try again</button>{/if}
      {:else if !owner}
        <h2>Set up on the host computer</h2><p class="lede">Open Help there and choose Run setup again. You can still work on projects here.</p>
      {:else}
        {#if journal.unreadable}<p role="alert">The setup file could not be read. Check the file beside your settings before saving.</p>{/if}
        <header inert={adding}>
          <div class="eyebrow">Step {at + 1} of {steps.length}</div>
          <h2 tabindex="-1" bind:this={title} aria-label={`Step ${at+1} of ${steps.length}. ${current.question}`}>{current.question}</h2>
          <p class="lede">{reasons[step]}</p>
          {#if waitingFiles.length}
            <p class="note" role="status">{waitingFiles.length === 1 ? waitingFiles[0].name : waitingFiles.length + ' recordings'} · Waiting here until you open {waitingFiles.length === 1 ? 'it' : 'them'}.
              <button class="btn ghost sm" onclick={() => waitingFiles = []}>Remove</button>
            </p>
          {/if}
        </header>
        {#if step === 'language'}
          <div class="answers">
            {@render row('globe', 'Menus and buttons', 'English')}
            <label class="answer"><Icon name="sound" /><span>Spoken language</span>
              <select class="input" bind:value={taste.language} aria-label="Spoken language">
                {#each languages as [code, name]}<option value={code} lang={code}>{name}</option>{/each}
              </select>
            </label>
          </div>
          <div class="summary">
            <button class="thumbnail" aria-label="Preview your taste" onclick={() => show('taste')}>
              <TasteFrame name={taste.profile} facts={taste.facts} />
            </button>
            <h3>Suggested for you</h3>
            <p>{hw?.name || (failed ? 'This computer' : 'Checking this computer…')} · {taste.review === 'guided' ? 'Guided review' : taste.review} · {taste.label}</p>
            <p>{root?.path ?? 'Projects folder'} · {hub.signedIn ? hub.label : 'No account needed'}</p>
            <p>{writer} · {updateLine} · {privacy?.sending ? 'Reports on' : 'Reports off'}</p>
            {#if blocked && !checkingFolder}<p>Check the projects folder before adding a recording.</p>{/if}
            {#if workers.length}<p>Paired with {workers.map(w => w.name).join(', ')}. No new sharing.</p>{/if}
            <p>{taste.subtitles === 'off' ? 'Captions off' : taste.subtitles === 'shorts' ? 'Captions on Shorts' : 'Captions on'} · Built-in effects</p>
            {#if features.length}<p>Sample checks · {plugins.filter(p => features.includes(p.id)).map(p => p.name).join(', ')}</p>{/if}
            {#if postponed}<p>Speech downloads are left for later.</p>{:else}<Downloads summary />{/if}
          </div>
          {#if change}
            <p class="note">If the language is unclear, choose it on the storyboard. Automatic word cuts work in English.</p>
            <Appearance />
            <details><summary>Keyboard shortcuts</summary><Shortcuts /></details>
          {/if}
        {:else if step === 'computers'}
          {#if hw}
            <div class="answers">
              {@render row('chip', hw.name || 'This computer', hw.cpu.cores + ' threads' + (storage?.ram ? ' · ' + storage.ram + ' GB memory' : ''))}
              {@render row('monitor', gpu?.name || 'Processor', gpu?.does_text || hw.cpu.does_text)}
              {#if root}{@render row('folder', 'Free space', bytes(root.free))}{/if}
            </div>
          {:else if failed}<p role="alert">Could not check this computer.</p><button class="btn" onclick={devices}>Try again</button>
          {:else}<p role="status">Checking the processor and video encoders…</p>{/if}
          {#if change && hw}<HardwareChoice {hw} bind:choice pairs={!!app.caps.workers} />{/if}
          {#if app.caps.workers}<Mesh address={hw?.address} bind:workers bind:adding refresh={() => { void devices(); void downloads.refresh(); }} />{/if}
          <ManagedInstalls />
          {#if app.caps.doctor}<details open={change}><summary>Video tools</summary><DoctorCheck auto /></details>{/if}
        {:else if step === 'projects'}
          <div class="answers">
            {@render row('folder', hw?.name || 'Projects folder', root?.path ?? (checkingFolder ? 'Checking…' : 'Check the folder'))}
            {@render row('film', 'First cut', taste.review === 'guided' ? 'Guided review' : taste.review)}
            {@render row('person', 'Rushes account', hub.signedIn ? hub.label || 'Signed in' : 'Signed out')}
          </div>
          <p class="note">{root?.ok ? bytes(root.free) + ' free. ' : ''}Your original stays intact. Files chosen in a browser are copied here.</p>
          {#if blocked && !checkingFolder}<p role="alert">Check free space and write access. You can skip this step.</p>{/if}
          {#if change || blocked}
            {#if folderKey}<button class="btn" onclick={() => location.assign('/desktop/setup/folder?key=' + encodeURIComponent(folderKey))}>Choose folder…</button>
            {:else}<p class="note">For a different folder, restart Rushes on this computer with <code>rushes serve --root "FOLDER"</code>.</p>{/if}
            <details open={blocked}><summary>Storage checks</summary>
              {#each storage?.disks ?? [] as d}<p class="note">{d.label} · {d.path} · {d.ok ? bytes(d.free) + ' free' : 'Cannot write here'}</p>{/each}
              <button class="btn sm" disabled={checkingFolder} onclick={checkFolder}>Check again</button>
            </details>
            <label class="answer"><span>Review</span><select class="input" bind:value={taste.review}>
              <option value="hands-off">Hands-off · Run through</option><option value="guided">Guided · Review the storyboard</option><option value="hands-on">Hands-on · Approve each stage</option>
            </select></label>
            {#if app.caps.imports}
              <details><summary>Google Drive and Dropbox</summary>
                <p class="note">Choose Import in a new project. Allow the browser to open the file picker. Only selected files are copied to this computer. Check their size before you start.</p>
              </details>
            {/if}
          {/if}
          {#if app.caps.hub && hub.state?.enabled && !hub.elsewhere}
            <details open={hub.signing || change}>
              <summary>{hub.signedIn ? 'Your account' : 'Sign in for saved tastes'} · Optional</summary>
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
          <div class="answers">
            {@render row('sound', 'Spoken language', spoken)}
            {@render row('pencil', 'Writing', writer)}
          </div>
          {#if app.caps.local_models}<Downloads speech />
          {:else}<p class="note">This installation can use the example transcript. To manage speech tools, open Rushes on the host computer.</p>{/if}
          {#if change}
            {#if app.caps.local_models}<LocalModels profile={taste.profile} highlight={app.repairJob} setup />{/if}
            {#if app.caps.ai_services}
              <details><summary>Writing services and spending limits</summary><AiChoice setup bind:current={ai} onchange={data => { if (data.provider !== 'auto' || journal.writer) changedAI = true; }} /></details>
            {/if}
          {/if}
        {:else if step === 'extras'}
          {#if change}
            <PluginSettings bind:checks={features} onupdates={() => show('privacy', true)} />
            <details><summary>Sound, pictures and more</summary><OptionalTools /></details>
          {:else}
            <div class="plugins">
              {#each plugins as p (p.id)}
                <button class="plugin" onclick={() => show('extras', true)}>
                  {#if p.sample}<img src={app.client.pluginSample(p.id, 'webp')} alt={p.description} />{/if}
                  <strong>{p.name}</strong><small>{p.ready ? 'Installed' : p.installable ? bytes(p.download_bytes) : p.reason}</small>
                </button>
              {/each}
            </div>
            <p class="note">Choose Change to play real examples. Installing a plugin still leaves you in control of which scenes use it.</p>
          {/if}
        {:else if step === 'privacy'}
          <div class="answers">
            {@render row('download', 'Updates', updateLine)}
            {@render row('lock', 'Usage reports', privacy?.collecting ? reports ? 'On' : 'Off' : 'No collector · Off')}
            {@render row('eye', 'Spoken privacy checks', 'On by default')}
          </div>
          <p class="note">Downloads contact their publishers. Sign-in and saved tastes use the Rushes website. Your files stay here unless you choose to share them.</p>
          {#if change}
            {#if updates.shown}<UpdateSettings />{/if}
            {#if privacy}
              <details><summary>Usage reports</summary>
                <UsageReports setup review bind:on={reports} />
              </details>
            {/if}
            <Privacy />
            <details><summary>Notices</summary><NoticeSettings /></details>
          {/if}
        {:else}
          <FirstVideo bind:this={video} {waitingFiles} {journal} {features} {blocked} {own} {leave} repair={s => show(s, true)} />
        {/if}
        {#if step !== 'video'}
          <div class="controls" inert={adding}>
            <button class="btn sm ghost" aria-expanded={change} onclick={() => show(step, !change)}><Icon name="sliders" size={14} />{change ? 'Hide choices' : 'Change'}</button>
            {#if change}<button class="btn sm ghost" onclick={suggest}>Use suggestion</button>{/if}
          </div>
        {/if}
      {/if}
    </div>
    {#if problem}
      <div class="problem"><span role="alert">{problem}</span>
        <button class="btn ghost sm" onclick={() => app.closeSetup()}>Leave without saving</button>
      </div>
    {/if}
    {#if owner}<div class="progress"><Downloads /></div>{/if}
    <footer inert={adding}>
      <button class="btn ghost back" disabled={busy} onclick={back}><Icon name="back" size={14} />Back</button>
      {#if loaded && owner}
        <button class="btn ghost" disabled={busy} onclick={() => next(false, true)}>Skip for now</button>
        {#if step === 'language'}<button class="btn" disabled={busy} onclick={() => next()}>Step by step</button>{/if}
        <button class="btn primary" disabled={busy || (step === 'language' || step === 'speech') && downloads.checking} onclick={() => next(step === 'language')}>{busy ? 'Saving…' : action}</button>
      {/if}
    </footer>
  </section>
</div>

<style>
  .scrim { z-index: 70; }
  .sheet { position: fixed; z-index: 71; inset: 0; margin: auto; display: grid; grid-template-columns: 214px minmax(0, 1fr); width: min(900px, calc(100vw - 2 * var(--s-6))); height: min(640px, calc(100dvh - 2 * var(--s-6))); border-radius: var(--r-lg); overflow: hidden; outline: none; background: var(--c-surface); }
  aside { min-height: 0; display: flex; flex-direction: column; padding: var(--s-7) var(--s-4) var(--s-5); background: var(--c-bg); border-inline-end: 1px solid var(--c-line); }
  h1 { padding-inline: var(--s-4); }
  nav { overflow: auto; padding: var(--s-2); margin: var(--s-6) calc(-1 * var(--s-2)); }
  ol { display: grid; gap: var(--s-1); padding: 0; margin: 0; list-style: none; }
  li button { display: flex; align-items: center; gap: var(--s-3); width: 100%; min-height: var(--h-touch); padding-inline: var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-muted); text-align: start; }
  li button:hover { color: var(--c-text); background: var(--c-hover); }
  li[aria-current] button { background: var(--c-raised); color: var(--c-text); font-weight: 550; }
  .num { display: grid; place-items: center; flex: none; width: 20px; height: 20px; border: 1px solid var(--c-line-strong); border-radius: 50%; font-size: var(--fs-sm); }
  li[aria-current] .num { color: var(--c-bg); background: var(--c-text); }
  .compact { display: none; }
  .quit { margin-top: auto; align-self: start; color: var(--c-muted); }
  .pane { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
  .body { flex: 1; overflow: auto; overscroll-behavior: contain; min-height: 0; padding: var(--s-8) var(--s-9) var(--s-5); overflow-wrap: anywhere; }
  header { margin-block-end: var(--s-6); }
  .eyebrow { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); font-weight: 500; margin-bottom: var(--s-3); }
  h2 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); letter-spacing: -0.025em; outline: none; }
  .lede { color: var(--c-muted); margin-block-start: var(--s-3); font-size: var(--fs-lg); line-height: var(--lh-lg); }
  h3 { margin-bottom: var(--s-3); }
  .answer { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); padding-block: var(--s-4); min-height: var(--h-touch); }
  .answer > :global(svg) { flex: none; color: var(--c-muted); }
  .answer > strong, .answer > select { margin-inline-start: auto; font-weight: 500; max-width: 66%; overflow-wrap: anywhere; }
  .answer + .answer { border-block-start: 1px solid var(--c-line); }
  .answers { padding-inline: var(--s-5); border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-raised); }
  .summary { margin-top: var(--s-7); display: flow-root; }
  .thumbnail { float: inline-end; width: 29%; aspect-ratio: 16/9; padding: 0; border: 0; background: transparent; border-radius: var(--r-sm); margin-inline-start: var(--s-4); }
  .thumbnail:hover { outline: 1px solid var(--c-text); }
  .summary p, .note { color: var(--c-muted); margin: var(--s-2) 0; }
  .note { margin-block: var(--s-4); }
  .plugins { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s-4); }
  .plugin { padding: 0; border: 0; text-align: start; display: flex; flex-direction: column; gap: var(--s-2); background: transparent; min-width: 0; }
  .plugin img { width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: var(--r-sm); margin-block-end: var(--s-2); }
  .plugin:hover img { outline-color: var(--c-text); }
  .plugin small { color: var(--c-muted); }
  details { margin-top: var(--s-4); border-top: 1px solid var(--c-line); padding-top: var(--s-3); }
  summary { cursor: pointer; min-height: var(--h-md); align-content: center; font-weight: 550; }
  .controls { display: flex; gap: var(--s-4); margin-top: var(--s-5); margin-inline-start: calc(-1 * var(--s-3)); }
  .progress, .problem { padding-inline: var(--s-9); }
  .problem, [role="alert"] { color: var(--c-warning); }
  .problem { max-height: 6lh; overflow: auto; padding-bottom: var(--s-3); }
  footer { display: flex; flex-wrap: wrap; gap: var(--s-3); align-items: center; justify-content: flex-end; flex: none; padding: var(--s-5) var(--s-7); border-block-start: 1px solid var(--c-line); }
  .back { margin-inline-end: auto; }
  .back, footer .ghost { color: var(--c-muted); }
  .ghost:hover { color: var(--c-text); }
  @media (max-width: 840px) {
    .sheet { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto minmax(0, 1fr); }
    aside { flex-direction: row; padding: var(--s-4) var(--s-5); justify-content: space-between; align-items: center; border: none; border-bottom: 1px solid var(--c-line); }
    .compact { display: block; min-width: 0; }
    h1, nav, .quit span { display: none; }
    .body { padding: var(--s-6); }
    .progress, .problem { padding-inline: var(--s-6); }
    footer { padding: var(--s-4); }
  }
  @media (max-width: 600px) {
    .sheet { width: 100%; height: 100dvh; border-radius: 0; }
    .body, .progress, .problem { padding-inline: var(--s-5); }
    .eyebrow { display: none; }
    .answer { gap: var(--s-2); }
    .answer > strong, .answer > select { max-width: 100%; }
    .answer > select { width: 100%; }
    .thumbnail { width: 35%; }
    .plugins { gap: var(--s-3); }
    .plugin strong { font-size: var(--fs-sm); }
    footer { gap: var(--s-2); }
    footer .btn { min-height: var(--h-touch); padding-inline: var(--s-3); }
    footer .primary { width: 100%; }
    .body :global(.set-row) { flex-wrap: wrap; gap: var(--s-3); }
  }
</style>
