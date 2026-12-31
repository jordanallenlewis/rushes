<script lang="ts">
  import { msg } from '../lib/locale';
  // Hardware: every device Rushes can use as one 56 px row with its live meters and a switch; the selected device's
  // reservation, connection and last jobs are in the inspector. A change is saved at once.
  import { onMount, tick, untrack } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { commands } from '../lib/commands.svelte';
  import { clock, computerGroups, copySize, deviceRows, jobTime, lastJobs, type DeviceRow, type Meter } from '../lib/hardware';
  import { choiceBody, currentChoice, holderText } from '../lib/setup';
  import { shell } from '../lib/shell.svelte';
  import { updates } from '../lib/updates.svelte';
  import { chrome } from '../lib/platform';
  import type { Hardware, HardwareChoice as Choice, HardwareLive, PairedWorker, NewSharingPair, Sharing, SharingPair, WorkerTest } from '../lib/types';
  import Readiness from '../components/Readiness.svelte';
  import { stepName } from '../lib/stepNames';
  import { whileVisible } from '../lib/whileVisible';
  import AddWorker from '../components/AddWorker.svelte';
  import FirewallStep from '../components/FirewallStep.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import { tools } from '../lib/tools.svelte';
  import OptionalTools from '../components/OptionalTools.svelte';
  import InstallStatus from '../components/InstallStatus.svelte';
  import { managed } from '../lib/managed.svelte';
  import ManagedInstalls from '../components/ManagedInstalls.svelte';
  import ThinBar from '../components/ThinBar.svelte';
  import Icon from '../components/Icon.svelte';
  import Inspector from '../components/Inspector.svelte';
  import PageHead from '../components/PageHead.svelte';
  import Toolbar from '../components/Toolbar.svelte';

  const KEEP = 'Keep the GPU reserved while the studio is open';
  let showTools = $state(false);
  let hw = $state<Hardware | null>(null); let live = $state<HardwareLive | null>(null);
  let choice = $state<Choice>({ gpu: true, worker: false, reserve: 'run' });
  let failed = $state(false); let said = $state(''); let busy = $state(false);
  let selected = $state<string | null>(null); let adding = $state(false); let offlineSince = $state<number | null>(null);
  let testing = $state(false); let tested = $state<WorkerTest | null>(null);
  let saving = false; let again = false; let sampling = false; let misses = $state(0); let started = false;
  let list = $state<HTMLUListElement>();
  let more = $state(false); // "More options" stays open once it was opened, whatever the switch in it says
  let paired = $state<PairedWorker[]>([]); let sharing = $state<Sharing | null>(null); let sharingBusy = $state(false);
  const sharingWanted = $derived(!!sharing && (sharing.on || !!sharing.waiting)); // where the switch stands

  const rows = $derived(hw ? deviceRows(hw, live, choice, offlineSince, paired) : []);
  const groups = $derived(hw ? computerGroups(hw, rows, paired, live) : []);
  let missingSince = $state<Record<string, number>>({});
  $effect(() => {
    const missing = groups.filter((g) => g.state.text === 'Offline').map((g) => g.id);
    const now = Date.now() / 1000;
    const previous = untrack(() => missingSince);
    missingSince = Object.fromEntries(missing.map((id) => [id, previous[id] ?? now]));
  });
  const current = $derived(rows.find((r) => r.id === selected) ?? null);
  const computer = $derived(groups.find((g) => g.id === (current?.worker ?? 'local')));
  const pairedOf = $derived(current?.worker && current.worker !== 'env' ? paired.find((w) => w.id === current.worker) ?? null : null);
  const open = $derived(shell.inspector('hardware'));
  const jobs = $derived(current ? lastJobs(live, current.id) : []);
  const reserved = $derived(!hw ? '' : hw.reserved.run ? `The GPU is reserved now by ${holderText(hw.reserved.run)}.` : hw.reserved.studio ? 'The GPU is reserved now for the open studio.' : '');
  const canKeep = $derived(!!hw && hw.gpu.available && choice.gpu && hw.gpu.missing === null);
  /** The one sentence this page is opened for: is there a problem, and where do the heavy steps run. */
  const facts = $derived.by(() => {
    if (!hw) return '';
    const bad = rows.find((r) => r.on && r.state.tone === 'danger');
    if (bad) return `${bad.name}: ${bad.state.text}`;
    const gpu = rows.find((r) => r.toggles === 'gpu' && r.on);
    const remote = rows.some((r) => r.worker && r.on && (r.state.tone === 'ready' || r.state.tone === 'busy'));
    return `Heavy steps run on ${gpu?.name ?? 'the processor'}${remote ? ', and on another device when it helps' : ''}.`;
  });
  const inspectorKeys = $derived(commands.shown('panel.inspector', 'Mod+Alt+I'));
  $effect(() => { document.title = 'Hardware · Rushes'; });

  let revision = 0;
  let editing = $state('');
  let draft = $state('');
  let renaming = $state(false);
  let field = $state<HTMLInputElement>();
  async function edit(id = '', name = '') {
    if (renaming) return;
    const previous = editing;
    editing = id;
    draft = name;
    await tick();
    if (id) { field?.focus(); field?.select(); }
    else list?.querySelector<HTMLButtonElement>(`[data-rename="${previous}"]`)?.focus();
  }
  async function rename(event: SubmitEvent) {
    event.preventDefault();
    if (renaming || !editing || [...draft].length > 60) return;
    renaming = true;
    try {
      const { name } = await app.client.renameComputer(editing, draft);
      revision++;
      if (hw && editing === 'local') {
        if (name) hw.name = name;
        else await load(true);
      } else if (hw?.worker && editing === 'env') {
        hw.worker.name = name || hw.worker.default_name || hw.worker.machine || hw.worker.address;
      } else {
        const worker = paired.find((w) => w.id === editing);
        if (worker) worker.name = name || worker.default_name || worker.machine || worker.address;
      }
      tested = null;
      said = draft ? 'Name saved.' : 'Default name restored.';
      renaming = false;
      await edit();
    } catch (e) { app.error(e, 'Could not save the name'); }
    finally { renaming = false; }
  }

  async function load(quiet = false) {
    try {
      const before = revision;
      const next = await app.client.hardware();
      if (before !== revision) return;
      if (next.worker?.state === 'missing') offlineSince ??= Date.now() / 1000; else offlineSince = null;
      hw = next; failed = false;
      if (!saving) choice = currentChoice(next);
      selected ??= deviceRows(next, null, choice, null, paired)[0]?.id ?? null;
    } catch (e) {
      if (quiet) return;
      failed = true; app.error(e, 'Could not look at this computer’s hardware');
    }
  }
  /** One sample of the meters. Three misses in a row and the numbers go: they would be old. */
  async function sample() {
    if (sampling || document.hidden) return;
    sampling = true;
    try { live = await app.client.hardwareLive(); misses = 0; } catch { if (++misses >= 3) live = null; } finally { sampling = false; }
  }
  /** The paired workers, asked now (each with a short timeout), and whether this computer is shared. */
  async function loadWorkers() {
    if (!app.caps.workers) return;
    const before = revision;
    try { const w = await app.client.workers(); if (before !== revision) return; paired = w.workers; sharing = w.sharing; } catch { /* the rows stay as they were */ }
  }
  /** While this computer is shared, its code, its pairs and a new pair show here as they change. */
  async function loadSharing() {
    if (!app.caps.sharing || !sharingWanted) return;
    try { sharing = await app.client.sharing(); } catch { /* the next tick asks again */ }
  }
  // capabilities arrive after the page
  $effect(() => { if (app.caps.setup && !started) { started = true; void load(); void loadWorkers(); if (app.caps.hardware_live) void sample(); } });
  onMount(() => {
    const fast = whileVisible(() => { if (app.caps.hardware_live) void sample(); void loadSharing(); }, 1000);
    const slow = whileVisible(() => { if (app.caps.setup && !saving) void load(true); }, 4000);
    const workersTick = whileVisible(() => void loadWorkers(), 15000);
    return () => { fast(); slow(); workersTick(); };
  });

  /** The controls stay enabled, so the keyboard focus stays where it is; a change made meanwhile is saved after. */
  async function save() {
    if (!hw) return;
    if (saving) { again = true; return; }
    saving = true; said = '';
    do {
      again = false;
      try { hw = await app.client.chooseHardware(choiceBody(hw, choice)); said = 'Saved. It applies to the next run.'; } catch (e) { said = ''; app.error(e, 'Could not save the hardware choice'); }
    } while (again);
    saving = false; choice = currentChoice(hw);
  }
  function set(next: Partial<Choice>) { choice = { ...choice, ...next }; void save(); }
  function checkUpdates() {
    app.go({ view: 'settings', section: 'updates' });
    if (!updates.waits && !updates.checking) void updates.check();
  }
  function toggle(r: DeviceRow) {
    if (r.toggles === 'device') void switchDevice(r);
    else if (r.toggles) set({ [r.toggles]: !r.on });
  }
  async function switchDevice(r: DeviceRow) {
    if (!r.worker || !r.backend) return;
    try {
      paired = (await app.client.setWorkerDevice(r.worker, r.backend, !r.on)).workers;
      said = 'Saved. It applies to the next run.';
    } catch (e) { app.error(e, 'Could not switch the device'); }
  }
  async function removePaired(w: PairedWorker) {
    try {
      paired = (await app.client.removeWorker(w.id)).workers;
      said = `${w.name || w.address} was removed. Neither device can use the other now.`;
      selected = rows[0]?.id ?? null;
    } catch (e) { app.error(e, 'Could not remove the device'); }
  }
  async function decide(body: Parameters<typeof app.client.decide>[0]) {
    sharingBusy = true;
    try { sharing = await app.client.decide(body); }
    catch (e) { app.error(e, 'Could not change download permission'); }
    finally { sharingBusy = false; }
  }
  const firewall = $derived(sharing?.firewall);
  /** The paired devices that tried and got no answer from this one, as the start of a sentence. */
  const keptOut = $derived(sharing?.on && firewall?.kept_out?.length ? `${firewall.kept_out.join(' and ')} ${firewall.kept_out.length > 1 ? 'get' : 'gets'} no answer` : '');
  let asking = $state(false); // the system shows its own question now, perhaps behind this window
  async function share(on: boolean, ask: string | boolean = false) {
    if (sharingBusy) return;
    sharingBusy = true; asking = !!ask;
    try { sharing = await app.client.setSharing(on, ask); } catch (e) { app.error(e, 'Could not change sharing'); } finally { sharingBusy = asking = false; }
  }
  /** A new pairing code on this computer's screen: the only place a code opens. */
  async function showCode() {
    if (sharingBusy) return;
    sharingBusy = true;
    try { sharing = await app.client.showSharingCode(); } catch (e) { app.error(e, 'Could not show a code'); } finally { sharingBusy = false; }
  }
  /** Remove the copies of footage paired devices sent here; what was freed and what was kept is said in the row. */
  let cleared = $state('');
  async function clearCopies() {
    if (sharingBusy) return;
    sharingBusy = true;
    try { const { cleared: done, ...now } = await app.client.clearCopies(); sharing = now; cleared = done.said; }
    catch (e) { app.error(e, 'Could not clear the copies'); }
    finally { sharingBusy = false; }
  }
  /** Remove a device paired with this one: its runs here stop, and neither can use the other. */
  async function removePair(p: SharingPair) {
    try {
      sharing = await app.client.removeSharingPair(p.id);
      said = `${p.name || 'That device'} was removed. Neither device can use the other now.`;
      void loadWorkers();
    } catch (e) { app.error(e, 'Could not remove the pair'); }
  }
  /** What the pair just made on this device can do. */
  function newPair(p: NewSharingPair): string {
    if (!p.both) return 'It may use this device.';
    if (p.reached === false) return 'It may use this device. This device gets no answer from it yet: look at the firewall there.';
    return p.reached === null ? 'It may use this device. It is not shared itself yet.' : 'You may use each other.';
  }
  /** The other direction for a device paired in one: this owner's click. The other owner agrees on that device. */
  async function bothWays(w: PairedWorker) {
    if (sharingBusy) return;
    sharingBusy = true;
    try {
      const r = await app.client.useBothWays(w.id);
      paired = r.workers; sharing = r.sharing;
      if (r.number === null) { await tick(); document.getElementById('hw-share')?.scrollIntoView({ block: 'center' }); }
    }
    catch (e) { app.error(e, 'Could not ask that device'); }
    finally { sharingBusy = false; }
  }
  async function answer(id: string, allow: boolean) {
    if (sharingBusy) return;
    sharingBusy = true;
    try { sharing = await app.client.answerPair(id, allow); said = allow ? 'Agreed. You may use each other in a moment.' : 'Nothing was changed.'; }
    catch (e) { app.error(e, 'Could not answer'); }
    finally { sharingBusy = false; }
  }
  // a device that pairs with this one shows in the list at once: this one may use it too
  const pairsNow = $derived((sharing?.pairs ?? []).map((p) => `${p.id}${p.both ? '+' : ''}`).join());
  let pairsSeen: string | null = null;
  $effect(() => {
    const now = pairsNow;
    if (!sharing) return;
    if (pairsSeen !== null && pairsSeen !== now) void untrack(loadWorkers);
    pairsSeen = now;
  });
  function when(t: number | null): string {
    return t ? new Date(t * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : 'never';
  }
  async function release() {
    busy = true; said = '';
    try {
      const r = await app.client.releaseHardware();
      said = r.kept.length ? `Still reserved until it ends: ${r.kept.map(holderText).join(', ')}.` : 'Released. Nothing was stopped.';
      await load();
    } catch (e) { app.error(e, 'Could not release the GPU'); } finally { busy = false; }
  }
  /** The selected paired worker, or the one RUSHES_REMOTE_URL names. */
  async function testWorker() {
    const id = pairedOf?.id ?? (hw?.worker ? 'env' : null);
    if (!id || testing) return;
    testing = true; tested = null;
    try {
      const r = await app.client.workerTest(id);
      tested = r;
      if (r.worker) paired = paired.map((w) => (w.id === r.worker.id ? r.worker : w));
    } catch (e) { app.error(e, 'Could not test the device'); } finally { testing = false; }
  }
  let expanded = $state<Record<string, boolean>>({});
  function select(id: string, reveal = true) {
    if (selected !== id) tested = null;
    selected = id;
    expanded[rows.find(r => r.id === id)?.worker ?? 'local'] = true;
    if (reveal) shell.setInspector(true, 'hardware');
  }
  function rowKeys(e: KeyboardEvent, i: number) {
    const to = e.key === 'ArrowDown' ? i + 1 : e.key === 'ArrowUp' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? rows.length - 1 : -1;
    if (to < 0 || to >= rows.length || to === i) return;
    e.preventDefault();
    select(rows[to].id, false);
    void tick().then(() => list?.querySelectorAll<HTMLElement>('.pick')[to]?.focus());
  }
  function added(worker: PairedWorker, all: PairedWorker[], now?: Sharing) {
    sharing = now ?? sharing;
    paired = all; adding = !!app.caps.readiness; tested = null;
    said = `${worker.name || worker.address} was paired. It applies to the next run.`;
    const first = deviceRows(hw!, live, choice, offlineSince, all).find((r) => r.worker === worker.id);
    if (first) select(first.id);
  }

  // what the palette asked for from another screen: the dialog, or the GPU's switch
  $effect(() => {
    const ask = shell.hardwareAsk;
    if (!ask || !hw) return;
    shell.hardwareAsk = null;
    if (ask === 'add-worker') adding = true;
    else {
      const gpu = rows.find((r) => r.toggles === 'gpu');
      if (gpu) { select(gpu.id); void tick().then(() => list?.querySelector<HTMLElement>(`[data-device="${gpu.id}"] .switch`)?.focus()); }
    }
  });

  onMount(() => commands.register([
    { id: 'panel.inspector', title: 'Show or hide the inspector', group: 'Hardware', keys: 'Mod+Alt+I / I', icon: 'inspector', menu: 'View', aliases: ['details', 'right pane'], run: () => shell.toggleInspector('hardware') },
    { id: 'hardware.toggle-gpu', get title() { return `Use the GPU for Rushes: turn ${choice.gpu ? 'off' : 'on'}`; }, group: 'Hardware', icon: 'chip', aliases: ['graphics card', 'cuda', 'cpu only'], when: () => rows.some((r) => r.toggles === 'gpu'), run: () => set({ gpu: !choice.gpu }) },
    { id: 'hardware.toggle-worker', get title() { return `Use the remote device for Rushes: turn ${choice.worker ? 'off' : 'on'}`; }, group: 'Hardware', icon: 'cloud', aliases: ['worker', 'remote', 'other computer'], when: () => !!hw?.worker, run: () => { expanded.env = true; set({ worker: !choice.worker }); } },
    { id: 'hardware.keep', get title() { return `${KEEP}: turn ${choice.reserve === 'studio' ? 'off' : 'on'}`; }, group: 'Hardware', icon: 'lock', aliases: ['reserve', 'reservation'], when: () => canKeep, run: () => set({ reserve: choice.reserve === 'studio' ? 'run' : 'studio' }) },
    { id: 'hardware.release', title: 'Release the GPU', group: 'Hardware', icon: 'undo', aliases: ['free', 'reservation'], when: () => !!reserved && !busy, run: () => void release() },
    { id: 'hardware.test-worker', title: 'Test the connection to the device', group: 'Hardware', icon: 'link', aliases: ['worker', 'ping', 'check'], when: () => (!!hw?.worker || !!pairedOf) && !!app.caps.workers, run: () => { if (!pairedOf) select('worker'); void testWorker(); } },
    { id: 'hardware.share', get title() { return `Others may use this device: turn ${sharingWanted ? 'off' : 'on'}`; }, group: 'Hardware', icon: 'link', aliases: ['share', 'device mesh', 'lan', 'network', 'pair'], when: () => !!app.caps.sharing && !!sharing, run: () => void share(!sharing?.on) },
  ]));
</script>

{#snippet meter(m: Meter | null, label: string, fallback: string)}
  <div class="meter">
    {#if m}
      <span class="num mono">{m.text}</span>
      <div class="bar" role="meter" aria-label={label} aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(m.pct)} aria-valuetext={m.text}><i style:width="{m.pct}%"></i></div>
    {:else}
      <span class="num mono none">{fallback}</span>
      <div class="bar"></div>
    {/if}
  </div>
{/snippet}

{#snippet copiesRow(c: NonNullable<Sharing['copies']>)}
  <div class="srow" data-testid="sharing-copies">
    <span class="what">Copies of footage</span>
    <div class="says">{c.files ? copySize(c.bytes) : 'None now'}{#if c.files && c.limit !== null}{' '}<span class="dim">of at most {copySize(c.limit)}</span>{/if}<small id="hw-copies-about">{c.about}</small>
      <span role="status" aria-live="polite" class="cleared">{cleared}</span></div>
    {#if (c.files || cleared) && app.caps.open_folder}
      <button class="btn" aria-describedby="hw-copies-about" aria-disabled={sharingBusy} onclick={clearCopies}>Clear copies</button>
    {/if}
  </div>
{/snippet}

{#snippet details()}
  <div class="insp" data-testid="device-details">
    {#if current}
      <header>
        <h2>{current.name === computer?.name ? current.name : `${computer?.name} · ${current.name}`}</h2>
        <p class="dim">{current.kind}{current.size ? ` · ${current.size}` : ''}</p>
      </header>
      <dl class="facts">
        <dt>State</dt><dd class={current.state.tone}>{current.state.text}</dd>
        {#if current.does && current.does !== current.state.text}<dt>Used for</dt><dd>{current.does}</dd>{/if}
        {#if current.memory}<dt>Memory</dt><dd class="num mono">{current.memory.text}</dd>{/if}
        {#if current.util}<dt>Load</dt><dd class="num mono">{current.util.text}</dd>{/if}
        {#if current.temp}<dt>Temperature</dt><dd class="num mono">{current.temp}</dd>{/if}
      </dl>
      {#if live}
        {@const missing = [!current.memory && 'memory use', !current.util && 'load', !current.temp && 'temperature'].filter(Boolean)}
        {#if missing.length}<p class="note">Not reported by this device: {missing.join(', ')}.</p>{/if}
      {/if}
      {#if current.about}<p class="note" data-testid="device-about">{current.about}</p>{/if}
      {#if current.warning}<p class="note warn"><Icon name="warn" size={12} />{current.warning}. Rushes never closes another program.</p>{/if}

      {#if current.toggles === 'gpu' && hw}
        <section aria-labelledby="hw-reservation">
          <h3 class="label" id="hw-reservation">Reservation</h3>
          {#if hw.gpu.missing}<p class="note warn"><Icon name="warn" size={12} />{hw.gpu.missing} Runs stop at the start until it is back or you turn it off.</p>
          {:else if !choice.gpu}<p class="note">Off: the models and the export run on the CPU, which takes longer.</p>
          {:else}<p class="note">Reserved for Rushes while a run is active; other programs can still use it.{#if hw.gpu.available && !hw.programs.known}{' '}This GPU's driver does not say which other programs use its memory.{/if}</p>{/if}
          {#if reserved}
            <p class="now">{reserved}</p>
            <button class="btn" disabled={busy} data-command="hardware.release" onclick={release}>Release the GPU</button>
            <p class="note">Releasing does not stop a run. Other Rushes runs may then use the GPU at the same time.</p>
          {/if}
          {#if canKeep}
            <details class="more" open={more || choice.reserve === 'studio'} ontoggle={(e) => (more = e.currentTarget.open)}>
              <summary>More options</summary>
              <div class="opt">
                <span id="hw-keep">{KEEP}</span>
                <button class="switch" role="switch" aria-checked={choice.reserve === 'studio'} aria-labelledby="hw-keep" aria-describedby="hw-keep-about" data-command="hardware.keep" onclick={() => set({ reserve: choice.reserve === 'studio' ? 'run' : 'studio' })}></button>
              </div>
              <p class="note" id="hw-keep-about">Other Rushes runs stay off the GPU until the studio closes, not only during a run.</p>
            </details>
          {/if}
        </section>
      {:else if current.worker === 'env' && hw?.worker}
        <section aria-labelledby="hw-connection">
          <h3 class="label" id="hw-connection">Connection</h3>
          {#if hw.worker.address}<p class="mono url" data-testid="worker-url">{hw.worker.address}</p>{/if}
          <p class="note">It gets the footage its models need. Rushes does not reserve it.</p>
          {#if current.state.tone === 'danger' && hw.worker.why}<p class="note bad"><Icon name="warn" size={12} />It did not answer: {hw.worker.why}</p>{/if}
          {#if app.caps.workers}
            <button class="btn" disabled={testing} data-command="hardware.test-worker" onclick={testWorker}>{testing ? 'Testing…' : 'Test connection'}</button>
            <p class="result" class:bad={tested && !tested.ok} role="status" aria-live="polite">{#if tested}{tested.message}{/if}</p>
          {/if}
        </section>
      {:else if pairedOf}
        <section aria-labelledby="hw-connection">
          <h3 class="label" id="hw-connection">Connection</h3>
          <p class="mono url" data-testid="worker-url">{pairedOf.address}</p>
          <p class="note">Paired: an encrypted connection to the certificate it had when you paired. It gets the footage its models need.{pairedOf.version ? ` Rushes ${pairedOf.version}.` : ''}</p>
          {#if pairedOf.state === 'missing' || pairedOf.state === 'update'}<p class="note bad"><Icon name="warn" size={12} />{pairedOf.why}</p>{/if}
          {#if pairedOf.checking && current.state.tone === 'muted'}<p class="note" data-testid="worker-checking">It answers. What its graphics card can do is not known yet; this page looks again by itself.</p>{/if}
          {#if pairedOf.state === 'off'}<p class="note" data-testid="worker-off">Not used now: {pairedOf.why}.</p>{/if}
          {#if pairedOf.both}<p class="note" data-testid="worker-both">{sharing && !sharing.on ? 'This device uses that one. It cannot use this device while Others may use this device is off.' : pairedOf.reached === false ? 'This device uses that one. That one gets no answer from this device yet: look under Others may use this device. This changes by itself once it gets through.' : 'You may use each other.'}</p>
          {:else if pairedOf.offer}<p class="note" role="status" data-testid="worker-offer">Its screen shows <b class="mono">{pairedOf.offer}</b> now. Agree there when the number is the same.</p>
          {:else if pairedOf.both === false}
            <p class="note" data-testid="worker-oneway">One way: this device uses that one. {pairedOf.said ?? ''}</p>
            {#if app.caps.sharing}
              <button class="btn" data-testid="worker-use-both" disabled={sharingBusy} onclick={() => bothWays(pairedOf!)}>Use both ways</button>
              <p class="note">Asks that device’s owner, who agrees there. It switches on Others may use this device{sharing && !sharing.on && firewall?.state ? ': answer the firewall’s question there first, then choose this again' : ''}.</p>
            {/if}
          {/if}
          <button class="btn" disabled={testing} data-command="hardware.test-worker" onclick={testWorker}>{testing ? 'Testing…' : 'Test connection'}</button>
          <p class="result" class:bad={tested && !tested.ok} role="status" aria-live="polite">{#if tested}{tested.message}{/if}</p>
          <button class="btn ghost danger" data-testid="worker-remove" onclick={() => removePaired(pairedOf!)}>Remove this device</button>
          <p class="note">Removing ends the pair on both devices: there at once, or as soon as it is reachable.</p>
        </section>
      {:else if current.id === 'cpu'}
        <section aria-labelledby="hw-cpu">
          <h3 class="label" id="hw-cpu">Use</h3>
          <p class="note">Runs every step that needs no model, and all of them when the GPU is off.</p>
        </section>
      {:else}
        {@const why = hw?.gpus.find((g) => g.id === current.id)?.why}
        {#if why}<section aria-labelledby="hw-why"><h3 class="label" id="hw-why">Use</h3><p class="note">{why}</p></section>{/if}
      {/if}

      {#if live}
        <section aria-labelledby="hw-jobs">
          <h3 class="label" id="hw-jobs">Last jobs</h3>
          {#if jobs.length}
            <ol class="jobs">
              {#each jobs as j, i (i)}
                <li><span class="what">{stepName(j.what)}</span><span class="dim where">{j.project} · {clock(j.ended)}</span><span class="num mono">{jobTime(j.seconds)}</span></li>
              {/each}
            </ol>
          {:else}<p class="note">No recent jobs recorded for this device.</p>{/if}
        </section>
      {/if}
    {:else}
      <p class="note pad">Select a device to see its reservation and its last jobs.</p>
    {/if}
  </div>
{/snippet}

<Toolbar crumbs={[{ label: 'Hardware' }]}>
  {#snippet trailing()}
    {#if app.caps.setup || app.has('setup')}<button class="btn" data-command="hardware.add-worker" onclick={() => (adding = true)}><Icon name="plus" size={14} />Add device</button>{/if}
    <button class="btn icon ghost insp-toggle" data-command="panel.inspector" aria-label="{open ? 'Hide' : 'Show'} the inspector" aria-pressed={open} title="{open ? 'Hide' : 'Show'} the inspector ({inspectorKeys})" onclick={() => shell.toggleInspector('hardware')}><Icon name="inspector" /></button>
  {/snippet}
</Toolbar>
<div class="hardware">
  <main class="pane">
    <div class="start"><PageHead title="Hardware" facts={facts} /></div>
    <ManagedInstalls />
    {#if !app.caps.setup && app.capsLoaded}
      <EmptyState icon="chip" title="This Rushes server does not list its hardware"><p>There are no devices to choose here.</p></EmptyState>
    {:else if hw}
      {#if chrome === 'native' && !hw.gpu.available && !hw.gpus.length}
        <p class="note pad">No supported graphics card was found. Local models run on the processor.</p>
      {/if}
      {#each sharing?.asks ?? [] as a (a.id)}
        <section class="ask" role="alert" data-testid="sharing-ask">
          <p><b>{a.name}</b> asks that you may use each other. It uses this device already. Only agree when its screen shows <b class="mono">{a.number}</b>.</p>
          <p class="note">Steps of your edits, with the footage they need, may then run there. <span class="mono">{a.address}</span></p>
          <div class="acts">
            <button class="btn primary" disabled={sharingBusy} onclick={() => answer(a.id, true)}>Agree</button>
            <button class="btn" disabled={sharingBusy} onclick={() => answer(a.id, false)}>Not now</button>
          </div>
        </section>
      {/each}
      <header class="mesh">
        <h2>Device mesh</h2>
        <p class="note">{paired.some((w) => w.source === 'paired') ? 'This device and the ones paired with it. The heavy steps of an edit run on those you leave switched on.' : 'This device, and every device you pair with it. The heavy steps of an edit can then run on any of them.'}</p>
      </header>
      <ul class="devices" bind:this={list} aria-label="Devices">
        {#each groups as group (group.id)}
          {@const mismatch = paired.find(w => w.id === group.id && w.state === 'update' && w.update)}
          {@const shown = !!expanded[group.id]}
          {@const status = group.state.text === 'Offline' && missingSince[group.id] ? `Offline since ${clock(missingSince[group.id])}` : group.state.text}
          <li data-computer={group.id}>
            <div class="overview">
              <div class="identity">
              {#if editing === group.id}
                <form onsubmit={rename}>
                  <input class="input" aria-label="Computer name" placeholder="Default name" bind:this={field} bind:value={draft} disabled={renaming}
                    onkeydown={(e) => { e.stopPropagation(); if (e.key === 'Escape') { e.preventDefault(); void edit(); } }} />
                  <button class="btn sm" disabled={renaming || [...draft].length > 60}>Save</button>
                  <button type="button" class="btn sm ghost" disabled={renaming} onclick={() => edit()}>Cancel</button>
                  {#if [...draft].length > 60}<span class="note bad" role="alert">Use up to 60 characters.</span>{/if}
                </form>
              {:else}
                <div class="title">
                  <h2>{group.name}</h2>
                  {#if app.caps.workers && (group.id !== 'env' || hw.worker?.address)}
                    <button class="btn sm ghost" data-rename={group.id} aria-label="Rename {group.name}" onclick={() => edit(group.id, group.name)}><Icon name="pencil" size={14} /></button>
                  {/if}
                </div>
                <div class="kind">{group.id === 'local' ? msg('hardware.local') + ' · ' : ''}{group.devices.filter(d => d.name !== group.name).map(d => d.name).join(' · ') || group.devices[0]?.kind}</div>
              {/if}
              </div>
              <div class="loads">
                {#each group.devices as d (d.id)}
                  {#if d.util}
                    {@render meter({ ...d.util, text: `${d.kind === 'CPU' ? 'CPU' : 'GPU'} ${d.util.text}` }, msg('hardware.load', { computer: group.name, device: d.name }), '')}
                  {/if}
                {/each}
              </div>
              {#if app.caps.readiness && group.id !== 'env' && !mismatch && !adding && (group.id === 'local' || group.state.tone === 'ready')}
                <Readiness id={group.id} expanded={shown} oninstall={() => expanded[group.id] = true} />
              {:else}
                <span class="now {group.state.tone}">{status}</span>
              {/if}
              <button class="btn disclosure" aria-label={msg('hardware.detailsFor', { computer: group.name })} aria-expanded={shown} onclick={() => expanded[group.id] = !shown}>{msg('hardware.details')} <Icon name="chevron-down" size={12} /></button>
            </div>
            {#if mismatch}
              <div class="pad acts">
                {#if updates.here && mismatch.version}
                  <span class="note">This computer runs Rushes {updates.here.version}. {group.name} runs {mismatch.version}.</span>
                {/if}
                {#if mismatch.update === 'this computer' && updates.shown}
                  <button class="btn sm" onclick={checkUpdates}>{updates.waits ? 'View update' : 'Check for updates'}</button>
                {:else if mismatch.update === 'the other device'}
                  <span class="note">Updates are available under Settings on {group.name}.</span>
                {/if}
              </div>
            {/if}
            <div hidden={!shown}>
              <div class="cols" aria-hidden="true"><span>Device</span><span>Memory</span><span>Load</span><span>Temp</span><span>State</span><span class="use">Use</span></div>
            <ul class="devices" aria-label={group.name}>
              {#each group.devices as r (r.id)}
                <li class="drow" data-device={r.id} data-tone={r.state.tone} class:on={selected === r.id}>
                  <button class="pick" aria-current={selected === r.id ? 'true' : undefined} onclick={() => select(r.id)} onkeydown={(e) => rowKeys(e, rows.indexOf(r))}>
                    <span class="name">{r.name}</span>
                    <span class="kind">{r.kind}{#if !r.memory && r.size}{' · '}{r.size}{/if}</span>
                  </button>
                  {@render meter(r.memory, `Memory of ${r.name}`, '')}
                  {@render meter(r.util, `Load of ${r.name}`, '')}
                  <span class="temp num mono">{r.temp ?? ''}</span>
                  <div class="state">
                    <span class="now {r.state.tone}" data-testid="device-state">{r.state.text}</span>
                    {#if r.warning}<span class="warn" data-testid="device-warning" title="Rushes never closes another program, so close it yourself if you want the room.">{r.warning}</span>{/if}
                  </div>
                  {#if r.toggles}<button class="switch" role="switch" aria-checked={r.on} aria-label="Use {r.name} for Rushes" data-command="hardware.toggle-{r.toggles}" onclick={() => toggle(r)}></button>{:else}<span class="noswitch"></span>{/if}
                </li>
              {/each}
            </ul>
            </div>
          </li>
        {/each}
      </ul>
      <p class="said" role="status" aria-live="polite">{#if said}<Icon name="check" size={14} /><span>{said}</span>{/if}</p>
      {#if app.caps.sharing && sharing}
        <section class="share" aria-labelledby="hw-share" data-testid="sharing">
          <div class="computer">
            <h2 id="hw-share">Others may use this device</h2>
            <button class="switch" role="switch" aria-checked={sharingWanted} aria-labelledby="hw-share" aria-describedby="hw-share-about" disabled={sharingBusy} data-command="hardware.share" onclick={() => share(!sharingWanted)}></button>
          </div>
          <p class="note about" id="hw-share-about">{sharing.about}</p>
          {#if sharing.restored}<p class="note about" role="status" data-testid="sharing-restored">Sharing was on when Rushes closed, so it was switched on again.</p>{/if}
          {#if sharing.waiting}<p class="note about" role="status" data-testid="sharing-waiting">Sharing was on when Rushes closed, but it cannot start yet. Rushes keeps trying.</p>{/if}
          {#if sharing.error}<p class="note bad about"><Icon name="warn" size={12} />{sharing.error}</p>{/if}
          {#if firewall?.state && firewall.state !== 'open' && !firewall.reached}
            <div class="firewall" data-testid="sharing-firewall">
              <div role="status" aria-live="polite">
                {#if !sharing.on}<p class="lead">Not shared yet</p>
                {:else if keptOut}<p class="lead">{keptOut} from this device</p>{/if}
                <FirewallStep {firewall} {asking} />
              </div>
              {#if !sharing.on || firewall.state === 'ask'}
                <div class="acts">
                  <button class="btn primary" disabled={sharingBusy} data-testid="sharing-allow" onclick={() => share(true, firewall?.state === 'ask' && firewall.id)}>{firewall.state === 'ask' ? 'Continue' : 'Try again'}</button>
                  {#if !sharing.on}<button class="btn" disabled={sharingBusy} onclick={() => share(false)}>Not now</button>{/if}
                </div>
              {/if}
            </div>
          {/if}
          {#if keptOut && firewall?.state === 'open'}
            <p class="note bad about" role="status" data-testid="sharing-kept-out"><Icon name="warn" size={12} /><span>{keptOut} from this device, although its firewall lets others in. Check that both are on the same network and that no other security program here blocks Rushes. This goes away by itself once it gets through.</span></p>
          {/if}
          {#if sharing.on}
            {@const request = sharing.preparation}
            <div class="srows">
              <div class="srow">
                <span class="what">Address</span>
                <div class="says"><span class="mono" data-testid="sharing-address">{sharing.address}</span><small>Type it on the other device, under Add device.</small></div>
              </div>
              <div class="srow">
                <span class="what">Pairing code</span>
                <div class="says">{#if sharing.code}<span data-testid="sharing-code" aria-live="polite"><b class="mono code">{sharing.code}</b> <span class="dim">for {sharing.code_s} s</span></span>{/if}<small data-testid="sharing-both">{sharing.code ? '' : 'Open one when the other device asks for it. '}Both devices may then use each other.</small></div>
                <button class="btn" class:primary={!sharing.code && request?.state !== 'waiting' && firewall?.state !== 'ask'} data-testid="sharing-show-code" disabled={sharingBusy} onclick={showCode}>{sharing.code ? 'New code' : 'Show a code'}</button>
              </div>
              {#if firewall && !keptOut && (firewall.reached || firewall.state === 'open')}
                <div class="srow" role="status" aria-live="polite" data-testid="sharing-firewall">
                  <span class="what">Firewall</span>
                  <div class="says">{#if firewall.reached}Lets others in<small>Another device has connected.</small>
                    {:else}Set to let others in<small>No other device has connected yet. If one gets no answer, check that both are on the same network and that no other security program here blocks Rushes.</small>{/if}</div>
                </div>
              {/if}
              {#if app.caps.readiness}
                <div class="srow">
                  <span class="what">Missing parts</span>
                  <div class="says">Paired devices may add missing Rushes parts<small>{sharing.automatic ? 'On, also after a restart. They choose from Rushes’ own list of checked downloads, nothing else.' : 'Off: Rushes asks here each time.'}</small></div>
                  <button class="switch" role="switch" aria-checked={!!sharing.automatic} aria-label="Paired devices may add missing Rushes parts" disabled={sharingBusy} onclick={() => decide({ automatic: !sharing?.automatic })}></button>
                </div>
                {#if request?.state === 'waiting'}
                  <div class="srow" role="status">
                    <span class="what">Asked for now</span>
                    <div class="says">{sharing.pairs?.find(p => p.id === request.pair)?.name || 'A paired device'} wants to download {request.parts.map(p => p.name + ' (' + p.licence + ')').join(', ')} · {(request.total / 1e6).toFixed(1)} MB<small>{request.parts.map(p => p.does).filter(Boolean).join('. ')}</small></div>
                    <div class="acts">
                      <button class="btn" disabled={sharingBusy} onclick={() => decide({ key: request.key, allow: false })}>Not now</button>
                      <button class="btn primary" disabled={sharingBusy} onclick={() => decide({ key: request.key, allow: true })}>Allow</button>
                    </div>
                  </div>
                {:else if request?.state === 'downloading' || request?.state === 'paused'}
                  <div class="srow" role="status"><span class="what">Adding now</span><div class="says">{request.parts.map(p => p.name).join(', ')}<ThinBar label="Adding parts" done={request.done} total={request.total} text={request.message || 'Downloading and checking the files.'} paused={request.state === 'paused'} /></div>
                    <div class="acts"><button class="btn" disabled={sharingBusy} onclick={() => decide({ stop: request.key })}>Stop</button></div></div>
                {:else if request?.message}<div class="srow"><span class="what"></span><div class="says">{request.message}</div></div>{/if}
              {/if}
              {#if sharing.copies}{@render copiesRow(sharing.copies)}{/if}
            </div>
          {:else if firewall?.permission && firewall.state === null}
            <div class="srows">
              <div class="srow">
                <span class="what">Windows permission</span>
                <div class="says">Kept for the next time<small>Nothing here listens while this is off. Windows asks you to confirm the removal.</small></div>
                <button class="btn" disabled={sharingBusy} onclick={() => share(false, true)}>Remove the permission</button>
              </div>
              {#if sharing.copies?.files || (sharing.copies && cleared)}{@render copiesRow(sharing.copies)}{/if}
            </div>
          {:else if sharing.copies?.files || (sharing.copies && cleared)}
            <div class="srows">{@render copiesRow(sharing.copies)}</div>
          {/if}
          {#if !sharing.on && firewall?.undo}
            <div class="srows">
              <div class="srow undo" data-testid="sharing-undo">
                <span class="what">Firewall</span>
                <div class="says">Nothing here listens now<small>If you opened the port for Rushes in a terminal, this closes it again:</small><pre class="mono">{firewall.undo}</pre></div>
              </div>
            </div>
          {/if}
          {#if sharing.pairs?.length}
            <div class="cols pcols" aria-hidden="true"><span>May use this device</span><span>Added</span><span>Last used</span></div>
            <ul class="devices" aria-label="Who may use this device" data-testid="sharing-pairs">
              {#each sharing.pairs as p (p.id)}
                <li class="srow pair">
                  <span class="who"><span class="name">{p.name || 'A device'}</span><span class="kind">{p.both === false ? 'It uses this device, one way' : 'You are paired both ways'}</span></span>
                  <span class="added"><span class="cap">{'added '}</span>{when(p.added)}</span>
                  <span class="used"><span class="cap">{'last used '}</span>{when(p.used)}</span>
                  <button class="btn sm danger" aria-label="Remove {p.name || 'this device'}" onclick={() => removePair(p)}>Remove</button>
                </li>
              {/each}
            </ul>
          {/if}
          {#if sharing.paired}<p class="note ok about" role="status" data-testid="sharing-paired"><Icon name="check" size={12} />{sharing.paired.name || 'A device'} paired with this device. {newPair(sharing.paired)}</p>{/if}
        </section>
      {/if}
      {#if app.caps.setup}
        <div class="srow">
          <span class="what">Plugins</span>
          <div class="says">See what this computer can draw.</div>
          <a class="btn" href="#/settings/plugins">Open Plugins</a>
        </div>
        {#if !managed.parts || !showTools}<div class="pad"><InstallStatus /></div>{/if}
      {/if}
      {#if managed.parts && app.caps.setup}
        <details class="pad optional" bind:open={showTools}>
          <summary>Tools on this computer{#if showTools || tools.installing || tools.held} <small>{tools.status}</small>{/if}</summary>
          {#if showTools}<OptionalTools />{/if}
        </details>
      {/if}
      {#if misses >= 3}<p class="foot">Live readings are unavailable. Retrying…</p>{/if}
      {#if !app.caps.hardware_live && app.capsLoaded}<p class="foot">This version of Rushes does not report live memory and load. The states are checked every few seconds.</p>{/if}
    {:else if failed}
      <EmptyState icon="warn" title="Could not look at the hardware"><button class="btn" onclick={() => load()}>Try again</button></EmptyState>
    {:else}
      <div class="skeleton tall" aria-busy="true"></div>
    {/if}
  </main>
  {#if open}<div class="side"><Inspector label="Device" agent={details} /></div>{/if}
</div>

{#if adding}<AddWorker ownAddress={sharing?.address ?? hw?.address} onclose={() => (adding = false)} onadded={added} />{/if}

<style>
  .hardware { flex: 1; min-height: 0; display: flex; }
  .pane { flex: 1; min-width: 0; overflow: auto; padding: var(--s-4) var(--s-6) var(--s-8); }
  .side { flex: none; display: flex; min-height: 0; }
  .cols, .drow { display: grid; grid-template-columns: minmax(168px, 1.2fr) 176px 112px 56px minmax(168px, 1fr) 28px; align-items: center; column-gap: var(--s-6); padding: 0 var(--s-5); }
  .cols { height: var(--h-sm); color: var(--c-faint); font-size: var(--fs-micro); line-height: var(--lh-micro); font-weight: var(--fw-micro); letter-spacing: 0.04em; text-transform: uppercase; }
  .cols .use { justify-self: end; }
  .devices { list-style: none; margin: 0; padding: 0; }
  [data-computer] { border-top: 1px solid var(--c-line); }
  .overview { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 0.85fr) minmax(0, 1fr) auto; align-items: center; gap: var(--s-5); padding: var(--s-5); }
  .overview :global(.readiness) { grid-column: 1 / -1; order: 1; border-top: 1px solid var(--c-line); }
  .identity, .title h2, .overview .now { min-width: 0; overflow-wrap: anywhere; }
  .title, .identity form { display: flex; align-items: center; gap: var(--s-2); }
  .title h2 { font-size: var(--fs-lg); }
  .identity form { flex-wrap: wrap; }
  .identity input { width: 100%; }
  .loads { display: flex; gap: var(--s-3); flex-wrap: wrap; }
  .loads .meter { display: grid; flex: 1 1 9ch; }
  .loads .bar { height: 4px; border-radius: var(--r-sm); overflow: hidden; }
  .loads .bar i { background: var(--c-success); }
  .disclosure[aria-expanded=true] :global(svg) { transform: rotate(180deg); }
  @media (max-width: 900px) {
    .overview { grid-template-columns: minmax(0, 1fr) auto; gap: var(--s-3); padding: var(--s-4) var(--s-3); }
    .loads { grid-row: 2; grid-column: 1 / -1; }
    .loads:empty { display: none; }
    .disclosure { grid-row: 1; grid-column: 2; }
    .overview :global(.brief), .overview .now { grid-column: 1 / -1; }
    .overview button { min-height: var(--h-touch); }
  }
  .computer { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3); }
  .computer { margin-top: var(--s-4); padding: var(--s-2) var(--s-5); border-bottom: 1px solid var(--c-line); }
  .devices .devices .name, .devices .devices .kind { padding-left: var(--s-4); }
  .computer h2 { font-size: var(--fs-lg); overflow-wrap: anywhere; }
  .computer > button { margin-left: auto; }
  .undo pre { margin: var(--s-2) 0 0; white-space: pre-wrap; overflow-wrap: anywhere; user-select: all; }
  .said { overflow-wrap: anywhere; }
  .drow { position: relative; min-height: 56px; border-radius: var(--r-sm); }
  .drow + .drow::before { content: ''; position: absolute; top: 0; right: var(--s-5); left: var(--s-5); border-top: 1px solid var(--c-line); }
  .drow:hover, .drow.on { background: var(--c-hover); }
  .drow:hover::before, .drow.on::before, .drow:hover + .drow::before, .drow.on + .drow::before { border-color: transparent; }
  /* the whole row selects the device; the switch lies above that */
  .pick { display: grid; min-width: 0; padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: left; }
  .pick::after { content: ''; position: absolute; inset: 0; border-radius: var(--r-sm); }
  .pick:focus-visible { outline: none; }
  .pick:focus-visible::after { outline: 2px solid var(--c-focus); outline-offset: -2px; }
  .name { font-weight: 550; overflow-wrap: anywhere; }
  .kind { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .meter { display: grid; gap: var(--s-2); min-width: 0; }
  .meter .num, .temp { min-height: var(--lh-sm); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .meter .none, .temp { color: var(--c-muted); }
  .bar { height: 2px; border-radius: 0; background: var(--c-line); }
  .bar i { display: block; height: 100%; background: var(--c-muted); transition: width var(--m-fast) linear; }
  .state { display: grid; min-width: 0; }
  .state .now, .state .warn { overflow-wrap: anywhere; }
  .now { color: var(--c-muted); }
  .now.busy, .facts .busy { color: var(--c-text); }
  .now.danger, .facts .danger { color: var(--c-danger); }
  .state .warn { position: relative; z-index: 1; color: var(--c-warning); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  /* on a lit row the amber alone is under 4.5 : 1 in the light theme */
  .drow:hover .warn, .drow.on .warn { color: light-dark(color-mix(in srgb, var(--c-warning) 85%, var(--c-text)), var(--c-warning)); }
  .switch { position: relative; z-index: 1; }
  .noswitch { width: 28px; }
  .said { display: flex; align-items: center; gap: var(--s-2); min-height: var(--h-sm); margin-top: var(--s-4); padding: 0 var(--s-5); color: var(--c-success); }
  .foot { padding: 0 var(--s-5); color: var(--c-muted); font-size: var(--fs-sm); }
  .ask { margin: var(--s-4) 0; padding: var(--s-5); border: 1px solid var(--c-line-strong); border-radius: var(--r-md); }
  .acts { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-4); }
  .ask .acts { margin-top: var(--s-5); }
  .start { max-width: 1080px; padding: var(--s-5) var(--s-5) var(--s-7); }
  .pane > :global(*) { max-width: 1080px; }
  .mesh { padding: var(--s-2) var(--s-5) var(--s-5); }
  .share { margin-top: var(--s-7); }
  .share .about { padding: var(--s-3) var(--s-5) 0; }
  .share .ok { display: flex; align-items: center; gap: var(--s-2); color: var(--c-success); }
  .share .note.bad.about { margin-top: 0; }
  .firewall { display: grid; gap: var(--s-6); margin: var(--s-5) var(--s-5) 0; padding: var(--s-6); border: 1px solid var(--c-line-strong); border-radius: var(--r-md); }
  .lead { margin-bottom: var(--s-3); font-weight: 550; }
  /* the rows of this block stand in the columns of the devices above: what it is, what it says, what to press */
  .optional { margin-block: var(--s-5); }
  .optional summary { cursor: pointer; }
  .pad { padding-inline: var(--s-5); }
  .srows { margin: var(--s-3) 0 0; }
  .srow { position: relative; display: grid; grid-template-columns: minmax(168px, 1.2fr) 176px 112px 56px minmax(168px, 1fr) 28px; align-items: center; column-gap: var(--s-6); min-height: 56px; padding: var(--s-3) var(--s-5); }
  .srow + .srow::before { content: ''; position: absolute; top: 0; right: var(--s-5); left: var(--s-5); border-top: 1px solid var(--c-line); }
  .srow .what, .srow .who { font-weight: 550; }
  .srow .who { display: grid; min-width: 0; font-weight: inherit; }
  .srow .says { grid-column: 2 / 6; grid-row: 1; min-width: 0; max-width: 68ch; margin: 0; overflow-wrap: anywhere; }
  .srow small { display: block; color: var(--c-muted); }
  .srow > .btn, .srow > .switch, .srow > .acts { grid-column: 5 / -1; grid-row: 1; justify-self: end; }
  .srow:has(> .btn, > .acts) .says { grid-column: 2 / 5; }
  .srow .cleared:not(:empty) { display: block; margin-top: var(--s-2); }
  .srow .code { font-size: var(--fs-lg); line-height: var(--lh-lg); }
  .pcols { margin-top: var(--s-5); }
  .pcols span:nth-child(2), .pair .added { grid-column: 2 / 4; }
  .pcols span:nth-child(3), .pair .used { grid-column: 4 / 6; }
  .pair .used { grid-row: 1; }
  .pair .added, .pair .used { color: var(--c-muted); }
  .cap { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  .btn.danger { color: var(--c-danger); }
  .tall { height: 224px; margin: var(--s-6) var(--s-5); border-radius: var(--r-md); }

  .insp { flex: 1; min-height: 0; overflow: auto; padding: var(--s-6); }
  .insp h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); overflow-wrap: anywhere; }
  .dim { color: var(--c-muted); }
  .facts { display: grid; grid-template-columns: auto 1fr; gap: var(--s-2) var(--s-6); margin: var(--s-6) 0 0; }
  .facts dt { color: var(--c-muted); }
  .facts dd { margin: 0; text-align: right; overflow-wrap: anywhere; }
  .insp section { margin-top: var(--s-7); padding-top: var(--s-6); border-top: 1px solid var(--c-line); }
  .insp h3 { margin-bottom: var(--s-3); }
  .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .note.warn, .note.bad { display: flex; align-items: start; gap: var(--s-2); margin-top: var(--s-4); }
  .note.warn { color: var(--c-warning); }
  .note.bad { color: var(--c-danger); }
  .note :global(svg) { flex: none; margin-top: 2px; }
  .note.pad { padding: var(--s-4) 0; }
  .insp .now { margin-top: var(--s-5); color: var(--c-text); overflow-wrap: anywhere; }
  .insp .btn { margin: var(--s-4) 0; }
  .url { margin-bottom: var(--s-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .result { min-height: var(--lh-sm); color: var(--c-success); font-size: var(--fs-sm); line-height: var(--lh-sm); overflow-wrap: anywhere; }
  .result.bad { color: var(--c-danger); }
  .more { margin-top: var(--s-4); }
  .more summary { display: inline-flex; align-items: center; min-height: var(--h-sm); color: var(--c-muted); font-size: var(--fs-sm); list-style: none; }
  .more summary::-webkit-details-marker { display: none; }
  .more summary::after { content: '▾'; margin-left: var(--s-2); }
  .more[open] summary::after { content: '▴'; }
  .more summary:hover { color: var(--c-text); }
  .opt { display: flex; align-items: center; justify-content: space-between; gap: var(--s-6); min-height: var(--h-md); }
  .jobs { container-type: inline-size; list-style: none; margin: 0; padding: 0; }
  .jobs li { display: grid; grid-template-columns: 1fr auto; column-gap: var(--s-4); align-items: baseline; min-height: var(--h-touch); padding: var(--s-2) 0; }
  .jobs li + li { border-top: 1px solid var(--c-line); }
  .jobs .where { grid-area: 2 / 1; overflow: hidden; font-size: var(--fs-sm); line-height: var(--lh-sm); text-overflow: ellipsis; white-space: nowrap; }
  @container (max-width: 16em) { .jobs .where { overflow-wrap: anywhere; white-space: normal; } }
  .jobs .num { grid-area: 1 / 2 / 3 / 3; align-self: center; font-size: var(--fs-sm); }

  /* a narrow window: the inspector goes under the rows, and a row keeps its name, its state and its switch */
  @media (max-width: 1099px) {
    .hardware { flex-direction: column; overflow: auto; }
    .pane { flex: none; overflow: visible; }
    .side { border-top: 1px solid var(--c-line); }
    .side :global(.inspector) { width: 100%; border-left: 0; }
    .side :global(.edge) { display: none; }
  }
  @media (max-width: 859px) {
    .cols { display: none; }
    .drow { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 28px; }
    .meter, .temp { display: none; }
    .srow { grid-template-columns: minmax(0, 1fr) auto; }
    .srow .says, .srow:has(> .btn, > .acts) .says, .pair .added, .pair .used { grid-column: 1 / -1; grid-row: auto; padding-left: var(--s-4); }
    .srow > .btn, .srow > .switch, .srow > .acts { grid-column: 2; }
    .cols.pcols { display: block; line-height: var(--h-sm); }
    .pcols span + span { display: none; }
    .cap { position: static; width: auto; height: auto; clip: auto; white-space: normal; }
    .cap::first-letter { text-transform: uppercase; }
  }
  @media (max-width: 600px) {
    .pane { padding-inline: var(--s-2); }
    .computer { padding-inline: var(--s-3); }
    .computer > button:not(.switch) { min-height: var(--h-touch); }
    .drow { column-gap: var(--s-2); padding-inline: var(--s-3); }
    .start, .mesh, .pad, .pcols, .srow, .share .about { padding-inline: var(--s-3); }
    .firewall { margin-inline: var(--s-3); padding: var(--s-5); }
    .srow > .btn { min-height: var(--h-touch); }
  }
  @media (pointer: coarse) {
    .drow { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 44px; min-height: 64px; }
    .cols, .meter, .temp { display: none; }
    .noswitch { width: 44px; }
    .opt { min-height: var(--h-touch); }
    .more summary { min-height: var(--h-touch); }
  }
</style>
