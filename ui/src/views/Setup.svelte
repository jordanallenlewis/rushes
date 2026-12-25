<script lang="ts">
  // The first run, as a sheet over the project list: hardware, AI, then footage. Every step has a working default, so
  // "Continue" to the end is a complete setup. Once usage reports are collected they are a step too, and after an update
  // the only one (#/setup/reports): nothing is sent before it was seen. Escape closes the sheet and the empty list still offers it; "Skip setup"
  // ends the first run for good.
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { Hardware, HardwareChoice as Choice, SetupCheck } from '../lib/types';
  import { choiceBody, currentChoice, estimateText, hasGpu, setupSteps, type SetupStep } from '../lib/setup';
  import { projectFromFiles } from '../lib/dropped';
  import AddWorker from '../components/AddWorker.svelte';
  import AiChoice from '../components/AiChoice.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import HardwareChoice from '../components/HardwareChoice.svelte';
  import DoctorCheck from '../components/DoctorCheck.svelte';
  import type { DoctorRow } from '../lib/doctor';
  import Icon from '../components/Icon.svelte';
  import { hub } from '../lib/hub.svelte';
  import SignIn from '../components/styles/SignIn.svelte';
  import UsageReports from '../components/UsageReports.svelte';

  const only = app.route.section === 'reports';
  let collecting = $state(false); let reports = $state(true);
  const steps = $derived(setupSteps(collecting, only));

  let adding = $state(false);
  let paired = $state('');
  async function useWorker(name: string) {
    adding = false;
    paired = `Paired with ${name}.`;
    busy = true;
    check = null;
    try {
      hw = await app.client.chooseHardware({ worker: true });
      choice.worker = true;
      paired += ' Runs stop if no chosen device answers.';
    } catch (e) { app.error(e, 'Paired, but could not save the choice'); }
    finally { busy = false; }
  }

  let step = $state<SetupStep>(only ? 'reports' : 'hardware'); let testing = $state(false); // the check of the choices, shown in place of the AI step
  let sheet = $state<HTMLElement | null>(null); let title = $state<HTMLHeadingElement | null>(null); let go = $state<HTMLButtonElement | null>(null);
  let hw = $state<Hardware | null>(null); let choice = $state<Choice>({ gpu: true, worker: false, reserve: 'run' }); let failed = $state(false);
  let ai = $state<string | null>(null); let busy = $state(false); let check = $state<SetupCheck | null>(null);
  let files = $state<File[]>([]); let over = $state(false); let picker = $state<HTMLInputElement | null>(null);
  // what stops a run is said on the page; the list it comes from is folded away
  let doctor = $state<ReturnType<typeof DoctorCheck> | null>(null); let blocking = $state<DoctorRow[]>([]); let toolsLine = $state('');
  const at = $derived(steps.findIndex((s) => s.id === step));
  const cpuOnly = $derived(hw !== null && !hasGpu(hw) && !hw.worker && !paired); // nothing to choose
  const changed = $derived(hw !== null && JSON.stringify(choiceBody(hw, choice)) !== JSON.stringify(choiceBody(hw, currentChoice(hw))));
  const estimate = $derived(check ? estimateText(check) : null);
  const canUpload = $derived(!!app.caps.new_take && !!app.caps.upload);
  $effect(() => { document.title = only ? 'Usage reports · Rushes' : `Set up: ${steps[at].label} · Rushes`; });
  // the capabilities can arrive after the sheet, when the page opens on it
  $effect(() => { if (app.caps.telemetry) app.client.telemetry().then((s) => { collecting = s.collecting; reports = s.enabled; }).catch(() => undefined); });
  $effect(() => { void ai; check = null; }); // a result is about the service chosen then

  async function load() {
    failed = false;
    try { hw = await app.client.hardware(); choice = currentChoice(hw); } catch (e) { failed = true; app.error(e, 'Could not look at this computer’s hardware'); }
  }
  let plan = $state<Awaited<ReturnType<typeof app.client.setupTools>> | null>(null);
  let installing = $state(false);
  let result = $state(''); let reason = $state('');
  let closed = false;
  async function loadTools() {
    try { plan = await app.client.setupTools(); }
    catch { result = 'The list of tools could not be loaded. You can go on without it.'; }
  }
  async function install() {
    if (installing) return;
    installing = true;
    result = reason = '';
    try {
      let job = await app.client.installBest();
      while (!closed && (job.state === 'running' || job.state === 'paused')) {
        job = await app.client.runInfo(job.run_id);
        if (job.state === 'running' || job.state === 'paused') await new Promise(resolve => setTimeout(resolve, 1000));
      }
      if (closed) return;
      result = job.state === 'done' ? 'Installation complete.' : 'The installation did not finish. Check the internet connection and the free space on the disk, then try again.';
      if (job.state !== 'done') reason = job.envelope?.error?.message || job.stderr_tail?.trim().split('\n').at(-1) || '';
      await loadTools();
    } catch (e) { app.error(e, 'Could not check the installation'); }
    finally { installing = false; }
  }
  onMount(() => {
    if (!only) { void loadTools(); void load(); }
    // the list behind the sheet is out of reach while it is open
    const behind = document.querySelector('.app');
    behind?.setAttribute('inert', '');
    title?.focus();
    return () => { closed = true; behind?.removeAttribute('inert'); };
  });
  async function show(next: SetupStep, check = false) { step = next; testing = check; await tick(); title?.focus(); }
  async function saveHardware(): Promise<boolean> {
    if (!hw || !changed) return true;
    try { hw = await app.client.chooseHardware(choiceBody(hw, choice)); choice = currentChoice(hw); check = null; return true; } catch (e) { app.error(e, 'Could not save the hardware choice'); return false; }
  }
  async function runCheck() {
    if (busy) return;
    busy = true;
    try { check = await app.client.setupCheck(); } catch (e) { app.error(e, 'The check did not run'); } finally { busy = false; }
    await tick();
    if (testing) go?.focus(); // the pressed button was disabled meanwhile
  }
  /** Leaving the setup, finished or skipped, ends the first run. Not being able to note that must not hold anyone up. */
  async function leave(to: () => void) {
    await app.client.setupDone().catch(() => undefined);
    to();
  }
  const projects = () => app.go({ view: 'takes', take: null });
  async function next() {
    if (busy) return;
    if (step === 'hardware') {
      busy = true;
      const saved = await saveHardware();
      busy = false;
      if (saved) void show('ai');
    } else if (step === 'reports') {
      busy = true;
      try { await app.client.setTelemetry({ enabled: reports, seen: true }); } catch (e) { app.error(e, 'Could not save the choice'); return; } finally { busy = false; }
      if (only) projects(); else void show('footage');
    } else if (step === 'ai') void show(steps[at + 1].id);
    else {
      busy = true;
      await leave(() => (files.length ? void projectFromFiles(files) : app.caps.new_take ? app.go({ view: 'new', take: null }) : projects()));
      busy = false;
    }
  }
  async function tryExample() {
    busy = true;
    try { const r = await app.client.example(); await leave(() => app.go({ view: 'new', take: r.take })); } catch (e) { app.error(e, 'Could not add the example'); } finally { busy = false; }
  }
  function dropFiles(e: DragEvent) { e.preventDefault(); over = false; files = [...(e.dataTransfer?.files ?? [])]; }

  function key(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); projects(); return; }
    if (e.key === 'Tab' && sheet) {
      const all = [...sheet.querySelectorAll<HTMLElement>('button, [href], input, select, textarea, summary, [tabindex="0"]')].filter((el) => !el.hasAttribute('disabled') && el.tabIndex >= 0 && el.getClientRects().length);
      const here = document.activeElement;
      if (e.shiftKey && (here === all[0] || here === sheet || here === title)) { e.preventDefault(); all.at(-1)?.focus(); }
      else if (!e.shiftKey && here === all.at(-1)) { e.preventDefault(); all[0]?.focus(); }
    }
    if (!e.ctrlKey && !e.metaKey && !e.altKey) e.stopPropagation(); // a bare key is not a command while the sheet is open
  }
  const LOOKING = 'Looking at this computer: its graphics card, its processor, and which video encoders work. The first time can take a minute. You can continue meanwhile.';
  const STATE = { ok: { icon: 'check', text: 'Worked' }, failed: { icon: 'warn', text: 'Did not work' }, skipped: { icon: 'dot-lg', text: 'Not tested' } } as const;
</script>

<div class="smoke scrim" role="presentation" onmousedown={projects}></div>
<div inert={adding} class="sheet dialog" role="dialog" tabindex="-1" aria-modal="true" aria-labelledby="setup-name" bind:this={sheet} onkeydown={key}>
  <aside class="side">
    <h1 id="setup-name">{only ? 'Usage reports' : 'Set up Rushes'}</h1>
    {#if !only}<nav aria-label="Setup steps">
      <ol class:many={steps.length > 3}>
        {#each steps as s, i (s.id)}
          <li class:done={i < at} aria-current={s.id === step ? 'step' : undefined}>
            <button onclick={() => show(s.id)}><span class="mark num">{#if i < at}<Icon name="check" size={12} /><span class="sr-only">Done:</span>{:else}{i + 1}{/if}</span>{s.label}</button>
          </li>
        {/each}
      </ol>
    </nav>{/if}
    <button class="btn ghost skip" onclick={() => (only ? projects() : void leave(projects))}>{only ? 'Decide later' : 'Skip setup'}</button>
  </aside>

  <section class="pane">
    <div class="body">
      {#if step === 'hardware'}
        <h2 tabindex="-1" bind:this={title}>{cpuOnly ? 'Rushes will run its models on the CPU' : 'Choose the hardware Rushes may use'}</h2>
        <p class="lede" role="status">{!hw && !failed ? LOOKING : cpuOnly ? 'No GPU that can run the models was found. The CPU can run them; it takes longer.' : 'Keep this selection or change it. You can change it later in Settings.'}</p>
        {#if blocking.length}
          <!-- a part that is missing and stops every run is never folded away -->
          <div class="blocking" role="alert">
            <h3><Icon name="warn" size={14} />{blocking.length === 1 ? '1 thing' : `${blocking.length} things`} to fix before a run.</h3>
            <ul>{#each blocking as part (part.id)}<li><b>{part.title}</b> <span class="dim">{part.detail}</span> {part.fix}</li>{/each}</ul>
            <button class="btn" onclick={() => doctor?.check()}>Check again</button>
          </div>
        {/if}
        {#if hw}
          <HardwareChoice {hw} bind:choice pairs={!!app.caps.workers} />
        {:else if failed}
          <EmptyState icon="warn" title="Could not look at the hardware"><button class="btn" onclick={load}>Try again</button></EmptyState>
        {:else}
          <div class="skeleton tall" aria-busy="true" aria-label="Looking at this computer's hardware"></div>
        {/if}
        <p role="status">{paired}</p>
        {#if app.caps.workers}
          <details class="fold">
            <summary>Use another computer too</summary>
            <p class="note"><button class="btn" disabled={busy} onclick={() => (adding = true)}>Add device</button> Find devices on this network or type an address.</p>
          </details>
        {/if}
        <details class="fold">
          <summary>Tools on this computer<small>{installing ? 'Installing…' : !plan && !result ? 'Looking for optional tools…' : toolsLine}</small></summary>
          {#if plan?.items.length}
            <h3>Optional downloads</h3>
            <ul>
              {#each plan.items as item (item.id)}
                <li>{item.name} · {item.size} · {item.licence}</li>
              {/each}
            </ul>
            <button class="btn" disabled={installing} onclick={install}>{installing ? 'Installing…' : 'Install first-choice tools'}</button>
          {/if}
          {#each plan?.guides ?? [] as guide}<p class="dim">{guide}</p>{/each}
          <div role="status"><p>{result}</p>{#if reason}<small class="reason">{reason}</small>{/if}</div>
          {#if app.caps.doctor}<DoctorCheck bind:this={doctor} again="Check this computer again" auto={!!hw || failed} bind:blocking bind:line={toolsLine} />{/if}
        </details>
      {:else if step === 'ai' && !testing}
        <h2 tabindex="-1" bind:this={title}>Choose an AI service, or none</h2>
        <p class="lede">Rushes edits without AI. A service can suggest titles, chapters and cuts; Rushes still checks every suggestion.</p>
        <h3 class="sr-only">Services</h3>
        <AiChoice setup bind:current={ai} />
      {:else if step === 'ai'}
        <h2 tabindex="-1" bind:this={title}>Check that it works</h2>
        <p class="lede">Try a first cut on the sample take with its transcript, then check export speed separately.</p>
        <div aria-live="polite" aria-busy={busy}>
          {#if check}
            {#if check.edit}<p><strong>Sample edit · {check.edit.where}</strong> {check.edit.text}</p>{/if}
            <ul class="rows">
              {#each check.rows as r (r.what)}
                <li data-check={r.state}><span class="mark"><Icon name={STATE[r.state].icon} size={16} /><span class="sr-only">{STATE[r.state].text}:</span></span><div><p><strong>{r.what}</strong><span class="dim">{' · '}{r.where}</span></p><p class="dim">{r.text.replace(/`([^`]+)`/g, '“$1”')}</p></div></li>
              {/each}
            </ul>
            {#if estimate}<p class="note">{estimate}</p>{/if}
            {#if !check.ok}<p class="note">Something did not work. You can continue now and come back to it later.</p>{/if}
          {:else if busy}<p class="note">Testing. This can take a minute or two on a slow computer.</p>{/if}
        </div>
        <p class="tools"><button class="btn" disabled={busy} onclick={runCheck}>{busy ? 'Testing…' : check ? 'Test again' : 'Run the test'}</button><button class="btn ghost" onclick={() => show('ai')}>Back to the services</button></p>
      {:else if step === 'reports'}
        <h2 tabindex="-1" bind:this={title}>Help make Rushes faster</h2>
        <p class="lede">A small anonymous report after each run shows which steps are slow or fail, and on what kind of computer. Nothing is sent before you have answered this. Continue saves what the switch says, and you can change it any time in Settings.</p>
        <UsageReports setup bind:on={reports} />
      {:else}
        <h2 tabindex="-1" bind:this={title}>Add your footage</h2>
        <p class="lede">Start with one recording. Rushes makes a first edit and shows every decision, so you can change it.</p>
        {#if canUpload}
          <button class="zone" class:over data-testid="setup-drop" onclick={() => picker?.click()} ondragover={(e) => { e.preventDefault(); over = true; }} ondragleave={() => (over = false)} ondrop={dropFiles}>
            <Icon name="upload" size={20} />
            {#if files.length}
              <span class="big">{files.length === 1 ? files[0].name : `${files.length} files`} ready</span>
              <span class="dim">Continue starts a project with {files.length === 1 ? 'it' : 'them'}. Choose again to change.</span>
            {:else}
              <span class="big">Drop a recording here</span>
              <span class="dim">or choose files from this computer</span>
            {/if}
          </button>
          <input class="sr-only" type="file" multiple tabindex="-1" aria-hidden="true" accept="video/*,audio/*,.mkv,.mts" bind:this={picker} onchange={(e) => { files = [...(e.currentTarget.files ?? [])]; }} />
        {:else if !app.caps.new_take}
          <p class="note">New projects cannot be made here. Put a folder with your footage into the projects folder; it then shows up in the list.</p>
        {/if}
        {#if app.caps.example}<p class="or"><button class="btn ghost" disabled={busy} onclick={tryExample}>or try the example project</button></p>{/if}
        {#if app.caps.hub && hub.state?.enabled && !hub.elsewhere}
          {#if hub.handle}<p class="note" role="status">Signed in as {hub.handle}.</p>
          {:else}<details class="fold account"><summary>Rushes account<small>Optional</small></summary><SignIn plain aside why="Rushes does everything without an account. One is only for sharing your own styles, rating and commenting. You can sign in later in Settings." /></details>{/if}
        {/if}
        <p class="note">You can change your choices any time in <a href="#/settings" onclick={(e) => { e.preventDefault(); void leave(() => app.go({ view: 'settings', take: null })); }}>Settings</a>.</p>
      {/if}
    </div>
    <footer>
      {#if step === 'ai' && !testing}<button class="btn ghost test" onclick={() => show('ai', true)}>Test these choices</button>{/if}
      <button class="btn primary" bind:this={go} disabled={busy} onclick={next}>Continue</button>
    </footer>
  </section>
</div>

{#if adding}
  <div class="pairing">
    <AddWorker ownAddress={hw?.address} onclose={() => (adding = false)} onadded={(worker) => void useWorker(worker.name || worker.address)} />
  </div>
{/if}

<style>
  .reason { color: var(--c-muted); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .pairing { position: relative; z-index: 72; }
  .scrim { z-index: 70; }
  .sheet { position: fixed; z-index: 71; top: 50%; left: 50%; translate: -50% -50%; display: grid; grid-template-columns: 240px minmax(0, 1fr); width: min(45rem, calc(100vw - 2 * var(--s-6))); height: min(32.5rem, calc(100dvh - 2 * var(--s-6))); overflow: hidden; border-radius: var(--r-lg); outline: none; }
  .side { display: flex; flex-direction: column; min-height: 0; padding: var(--s-7) var(--s-5) var(--s-5); border-right: 1px solid var(--c-line); background: var(--c-surface); }
  h1 { padding: 0 var(--s-4); font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  ol { list-style: none; margin: var(--s-7) 0 0; padding: 0; display: grid; gap: var(--s-1); }
  ol button { display: flex; align-items: center; gap: var(--s-4); width: 100%; min-height: var(--h-md); padding: 0 var(--s-4); border: 0; border-radius: var(--r-sm); background: transparent; color: var(--c-muted); text-align: left; }
  ol button:hover { color: var(--c-text); }
  li[aria-current] button { background: var(--c-hover); color: var(--c-text); font-weight: 550; }
  ol .mark { flex: none; display: grid; place-items: center; width: 18px; height: 18px; border-radius: 50%; background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-micro); }
  li[aria-current] .mark { background: var(--c-text); color: var(--c-bg); }
  li.done .mark { color: var(--c-success); }
  .skip { margin-top: auto; align-self: start; color: var(--c-muted); }
  .skip:hover { color: var(--c-text); }

  .pane { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .body { flex: 1; min-height: 0; overflow: auto; padding: var(--s-7) var(--s-8) var(--s-6); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); font-weight: var(--fw-xl); outline: none; }
  .lede { margin: var(--s-2) 0 var(--s-4); color: var(--c-muted); }
  footer { flex: none; display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: var(--s-4); padding: var(--s-5) var(--s-8); border-top: 1px solid var(--c-line); }
  .test { margin-right: auto; margin-left: calc(-1 * var(--s-5)); color: var(--c-muted); }
  .tall { height: 160px; border-radius: var(--r-md); }
  .rows { list-style: none; margin: 0; padding: 0; }
  .rows li { display: flex; gap: var(--s-5); padding: var(--s-4) 0; }
  .rows li + li { border-top: 1px solid var(--c-line); }
  .rows p { overflow-wrap: anywhere; }
  .rows .mark { flex: none; margin-top: 2px; color: var(--c-muted); }
  [data-check='ok'] .mark { color: var(--c-success); }
  [data-check='failed'] .mark { color: var(--c-danger); }
  .dim, .note { color: var(--c-muted); }
  .note { margin-top: var(--s-5); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .note a { color: var(--c-text); }
  .fold { border-top: 1px solid var(--c-line); }
  .fold summary { display: flex; align-items: center; flex-wrap: wrap; column-gap: var(--s-3); min-height: var(--h-sm); font-weight: 550; list-style: none; cursor: pointer; }
  .fold summary::-webkit-details-marker { display: none; }
  .fold summary::after { content: '▾'; color: var(--c-muted); font-size: var(--fs-sm); }
  .fold[open] summary::after { content: '▴'; }
  .fold summary small { order: 1; margin-left: auto; color: var(--c-muted); font-weight: var(--fw-md); }
  .fold[open] { padding-bottom: var(--s-5); }
  .fold h3 { font-size: var(--fs-md); }
  .fold ul { margin: var(--s-2) 0 var(--s-4); padding-left: var(--s-6); }
  .fold .note { margin-top: 0; }
  .fold [role='status']:not(:has(p:empty)) { margin-block: var(--s-4); }
  .account { margin-top: var(--s-5); border-bottom: 1px solid var(--c-line); }
  .account[open] :global(.signin) { padding-top: var(--s-3); }
  .blocking { display: grid; justify-items: start; gap: var(--s-4); margin-bottom: var(--s-4); padding: var(--s-5); border-radius: var(--r-md); background: var(--c-danger-tint); }
  .blocking h3 { display: flex; align-items: center; gap: var(--s-3); color: var(--c-danger); font-size: var(--fs-md); }
  .blocking ul { display: grid; gap: var(--s-2); margin: 0; padding: 0; list-style: none; font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .blocking .dim { color: var(--c-text); }
  .tools { display: flex; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-6); }
  /* the one drop zone */
  .zone { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: var(--s-2); width: 100%; height: 160px; border: 1px dashed var(--c-line-strong); border-radius: var(--r-md); background: transparent; color: var(--c-muted); transition: background-color var(--m-fast) var(--ease); }
  .zone:hover, .zone.over { background: var(--c-hover); }
  .zone .big { max-width: 90%; overflow: hidden; color: var(--c-text); font-weight: 550; text-overflow: ellipsis; white-space: var(--one-line); }
  .zone .dim { font-size: var(--fs-sm); }
  .or { margin-top: var(--s-2); text-align: center; }
  .or .btn { color: var(--c-muted); }
  .or .btn:hover { color: var(--c-text); }

  @media (pointer: coarse) { ol button, .fold summary { min-height: var(--h-touch); } }
  @media (max-width: 37.5em) {
    .sheet { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto minmax(0, 1fr); width: 100vw; height: 100dvh; border-radius: 0; }
    .side { flex-direction: row; align-items: center; gap: var(--s-4); padding: var(--s-4) var(--s-5); border-right: 0; border-bottom: 1px solid var(--c-line); }
    h1 { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
    nav { flex: 1; min-width: 0; }
    ol { margin: 0; grid-auto-flow: column; grid-auto-columns: 1fr; }
    ol button { justify-content: center; padding: 0; }
    /* four names and "Skip setup" fit one line when only the open step shows its number */
    ol.many { grid-auto-columns: auto; }
    .many li:not([aria-current]) .mark { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
    .skip { margin: 0; }
    .body { padding: var(--s-6); }
    footer { padding: var(--s-5) var(--s-6); }
  }
  :global(html[data-text='large']) .side { flex-wrap: wrap; overflow: auto; }
  :global(html[data-text='large']) ol { grid-auto-flow: row; }
  :global(html[data-text='large']) ol .mark { width: 1.5rem; height: 1.5rem; }
</style>
