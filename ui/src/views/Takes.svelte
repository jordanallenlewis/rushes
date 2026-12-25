<script lang="ts">
  // The project list. A display row filters and sorts it and switches between a grid of cards and 56 px rows; a
  // project's picture skims through its frames under the pointer. Footage dropped anywhere here starts a project.
  import { ApiError } from '../lib/api';
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { autonomy } from '../lib/autonomy.svelte';
  import { commands } from '../lib/commands.svelte';
  import { readPref, writePref } from '../lib/prefs';
  import type { MeshDevice, Status, Take, TrashEntry } from '../lib/types';
  import { ago, leadRun, runTime, type RunRow } from '../lib/runs';
  import { DOCS_URL, FIRST_VIDEO_URL, HOME_FILTERS, fmtBytes, homeLayout, inFilter, profileName, projectState, stateTone, type HomeFilter, type HomeLayout, type ProjectState } from '../lib/home';
  import { expiresText, projectName, tabTitle, type ProjectName } from '../lib/projects';
  import { deleteProjects, hideTake, restoreProjects, type DeleteItem, type DeleteTarget } from '../lib/projectActions';
  import { updateText, type Stop } from '../lib/mesh.svelte';
  import { projectFromFiles } from '../lib/dropped';
  import { fmtTime } from '../lib/runModel';
  import { takeSources } from '../lib/sources';
  import { whileVisible } from '../lib/whileVisible';
  import DeleteDialog from '../components/DeleteDialog.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import MeshAsk from '../components/MeshAsk.svelte';
  import ProjectMenu from '../components/ProjectMenu.svelte';
  import RenameDialog from '../components/RenameDialog.svelte';
  import SkimThumb from '../components/SkimThumb.svelte';
  import SourceList from '../components/SourceList.svelte';
  import Toolbar from '../components/Toolbar.svelte';

  // `behind`: the list is the backdrop of the first-run sheet, which then owns the page title and the keys.
  let { behind = false }: { behind?: boolean } = $props();

  let takes = $state<Take[] | null>(null); let failed = $state<false | 'away' | 'error'>(false); let starting = $state<string | null>(null); let trying = $state(false);
  let live = $state<Record<string, Status>>({}); let times = $state<Record<string, Record<string, number | null>>>({});
  async function load() {
    try {
      takes = await app.here.takes(); failed = false;
      for (const t of takes) { const r = leadRun(t.runs, times[t.take]); if (r?.running) app.here.status(t.take, r.profile).then((s) => (live[t.take] = s)).catch(() => undefined); }
    } catch (e) { failed = e instanceof ApiError && e.status !== 0 ? 'error' : 'away'; if (takes) app.error(e, 'Could not list the projects'); }
  }
  const recall = readPref;
  const keep = writePref;

  // The first run is offered on a computer that has not finished or skipped it, and only before there is a project.
  // It opens by itself once; after that the empty list offers it.
  // It is asked at once and by itself: on a computer's first start everything else can take long.
  let setup = $state(false); let first = $state(false);
  let known = $state(false); // whether the first run is done is known
  onMount(() => { app.here.setup().then((s) => { setup = !s.done; first = !!s.first; known = true; }).catch(() => undefined); }); // an older serve has none
  $effect(() => {
    if (behind || !setup || !(first || takes?.length === 0) || recall('rushes.firstrun')) return;
    keep('rushes.firstrun', 'shown');
    app.go({ view: 'setup', take: null });
  });
  onMount(() => { void load(); void loadTrash(); return whileVisible(() => void load(), 4000); });
  // After an update of a Rushes that was set up before, the notice about usage reports opens once by itself. Nothing is
  // sent until it was answered there or in the settings. While nobody collects reports it never opens.
  let notice = $state(false);
  $effect(() => { if (app.hereCaps.telemetry && !behind) app.here.telemetry().then((s) => (notice = s.notice_due)).catch(() => undefined); });
  $effect(() => {
    if (behind || !known || !notice || !takes || (setup && (first || !takes.length)) || recall('rushes.reports')) return;
    keep('rushes.reports', 'shown');
    app.go({ view: 'setup', take: null, section: 'reports' });
  });
  $effect(() => { if (!behind) document.title = tabTitle(null); });

  // Projects (#256, #257): rename, delete one or several (select mode), and the trash of the last 7 days.
  let selecting = $state(false); let selected = $state<string[]>([]);
  let renaming = $state<{ take: string; run: RunRow; on: MeshDevice | null } | null>(null); let deleting = $state<DeleteItem[] | null>(null);
  let trash = $state<TrashEntry[]>([]);
  async function loadTrash() { if (!app.hereCaps.projects) return; try { trash = (await app.here.trash()).trash.filter((e) => !e.expired); } catch { /* an older serve: no trash */ } }
  const refresh = () => { void load(); void loadTrash(); };
  const itemsOf = (t: Take): DeleteItem[] => (t.runs as RunRow[]).map((r) => ({ take: t.take, profile: r.profile, name: projectName(t.take, r).name, running: !!r.running }));
  function toggle(take: string) { selected = selected.includes(take) ? selected.filter((x) => x !== take) : [...selected, take]; }
  function stopSelecting() { selecting = false; selected = []; }
  function selectAll() { selecting = true; selected = shown.filter((r) => !r.on && r.t.runs.length).map((r) => r.t.take); }
  async function confirmDelete(targets: DeleteTarget[], hide: boolean) { deleting = null; await deleteProjects(targets, refresh, hide); stopSelecting(); }
  // Hidden filter (#268): a take removed from the list stays on disk and comes back from here.
  let showHidden = $state(false);
  const hiddenCount = $derived((takes ?? []).filter((t) => t.hidden).length);
  $effect(() => { if (showHidden && !hiddenCount) showHidden = false; });
  async function saveName(name: string | null) {
    const r = renaming; renaming = null; if (!r) return;
    try { await app.clientOf(r.on?.device).rename(r.take, r.run.profile, name); if (r.on) void app.mesh.refresh(app.here); refresh(); } catch (e) { app.error(e, 'Could not rename the project'); }
  }
  async function restore(e: TrashEntry) { await restoreProjects([{ take: e.take, dry_run: false, permanent: false, bytes: e.bytes, projects: [{ profile: e.profile, name: e.name, bytes: e.bytes, trash_id: e.trash_id }] }], refresh); }
  // how far the runs of the other devices are: the list itself came with the devices
  $effect(() => {
    for (const { t, on } of app.mesh.pool([])) {
      const r = leadRun(t.runs);
      if (on && r?.running && on.state === 'ready') app.clientOf(on.device).status(t.take, r.profile).then((s) => (live[`${on.device}/${t.take}`] = s)).catch(() => undefined);
    }
  });
  const asked = new Set<string>();
  $effect(() => { for (const t of takes ?? []) for (const r of t.runs as RunRow[]) { const k = `${t.take}/${r.profile}`; if (t.runs.length < 2 || typeof r.updated === 'number' || asked.has(k)) continue; asked.add(k); app.here.status(t.take, r.profile).then((s) => (times[t.take] = { ...times[t.take], [r.profile]: runTime(r, s) })).catch(() => undefined); } });

  // What the list shows: every visible project with its state, then the filter and the order chosen in the display row.
  // The projects of the other devices of the mesh are in it too; one device can be chosen (ADR 0027).
  interface Row { key: string; on: MeshDevice | null; stop: Stop | null; t: Take; run: RunRow | undefined; state: ProjectState; profile: string; named: ProjectName; when: number }
  let filter = $state<HomeFilter>('all');
  let sort = $state<'recent' | 'name'>(recall('rushes.home.sort') === 'name' ? 'name' : 'recent');
  let chosenLayout = $state<string | null>(recall('rushes.home.layout'));
  let device = $state('all'); // `here`, or a device's id
  const holders = $derived(app.mesh.devices.filter((d) => d.takes.length || d.level !== 'none'));
  $effect(() => { if (device !== 'all' && !(holders.length && (device === 'here' || holders.some((d) => d.device === device)))) device = 'all'; });
  const pool = $derived(app.mesh.pool(takes ?? []).filter(({ t }) => !!t.hidden === showHidden));
  const rows = $derived<Row[]>(pool.filter(({ on }) => device === 'all' || device === (on?.device ?? 'here')).map(({ t, on }) => {
    const key = `${on ? `${on.device}/` : ''}${t.take}`;
    const run = leadRun(t.runs, times[key]);
    return { key, on, stop: on ? app.mesh.stop(on.device) : null, t, run, state: projectState(t.videos.length, run, live[key]), profile: run?.profile ?? 'talking-head', named: projectName(t.take, run), when: (run && runTime(run)) || 0 };
  }));
  const counts = $derived(Object.fromEntries(HOME_FILTERS.map((f) => [f.id, rows.filter((r) => inFilter(f.id, r.state.kind)).length])) as Record<HomeFilter, number>);
  const shown = $derived(rows.filter((r) => inFilter(filter, r.state.kind)).sort((a, b) => (sort === 'name' ? a.named.name.localeCompare(b.named.name) : Number(!!b.run?.running) - Number(!!a.run?.running) || b.when - a.when) || a.t.take.localeCompare(b.t.take) || a.key.localeCompare(b.key)));
  const layout = $derived<HomeLayout>(homeLayout(chosenLayout, rows.length));
  function setLayout(next: HomeLayout) { chosenLayout = next; keep('rushes.home.layout', next); }
  function setSort(next: string) { sort = next === 'name' ? 'name' : 'recent'; keep('rushes.home.sort', sort); }

  const hasSample = $derived(!!takes?.some((t) => t.take === 'sample-take'));
  async function start(r: Row) { const { t: { take }, profile } = r; const device = r.on?.device; starting = r.key; try { await autonomy.ready(app.here); await app.clientOf(device).run(take, { profile, ...(app.capsOf(device).storyboard_approval ? { storyboard: autonomy.of(profile) === 'hands-off' ? 'auto' : 'ask' } : {}) }); app.go({ view: 'run', take, profile, device }); } catch (e) { app.error(e, `Could not start ${take}`); } finally { starting = null; } }
  const needsNew = (r: Row) => (r.state.action.id === 'add' || r.state.action.id === 'start') && !app.capsOf(r.on?.device).new_take;
  /** What the row offers can be done now: a device that is off shows nothing, one with another release can be looked at. */
  const can = (r: Row) => !needsNew(r) && (!r.stop || (r.stop.look && r.on?.state === 'ready' && ['watch', 'review', 'open', 'storyboard'].includes(r.state.action.id)));
  function act(r: Row) {
    const { t, state, profile } = r; const device = r.on?.device;
    if (!can(r)) return;
    if (state.action.id === 'add' || state.action.id === 'start') return app.go({ view: 'new', take: t.take, device });
    if (state.action.id === 'storyboard') return app.go({ view: 'storyboard', take: t.take, profile, device });
    if (state.action.id === 'watch') return app.go({ view: 'run', take: t.take, profile, device });
    // a finished project opens where its video plays and can be changed; the files are one tab further
    if (state.action.id === 'review' || state.action.id === 'open') return app.go({ view: 'review', take: t.take, profile, device });
    return void start(r);
  }
  async function tryExample() { trying = true; try { const r = await app.here.example(); app.go({ view: 'new', take: r.take }); } catch (e) { app.error(e, 'Could not add the example'); } finally { trying = false; } }
  function metaText(r: Row): string {
    const { t, run } = r;
    const length = takeSources(t).find((s) => s.duration)?.duration;
    return [`${t.videos.length} file${t.videos.length === 1 ? '' : 's'}`, t.profiles.map(profileName).join(', '), length ? fmtTime(length) : '', run && runTime(run) ? ago(runTime(run)) : ''].filter(Boolean).join(' · ');
  }
  function menuOf(r: Row) {
    const { t, run, named, on } = r;
    if (on) return run && !r.stop ? [{ label: 'Rename', icon: 'pencil', run: () => (renaming = { take: t.take, run, on }) }] : [];
    return [
      ...(run && !t.hidden ? [{ label: 'Rename', icon: 'pencil', run: () => (renaming = { take: t.take, run, on }) }] : []),
      ...(!t.hidden && (app.mesh.opened || app.mesh.devices.length > 0 || t.kept) ? [{ label: t.kept ? 'Show on your device mesh' : 'Keep off your device mesh', icon: t.kept ? 'link' : 'lock', run: () => void keepHere(t, !t.kept) }] : []),
      t.hidden ? { label: 'Show in list', icon: 'eye', run: () => void hideTake(t.take, named.name, false, refresh) } : { label: 'Remove from list', icon: 'eye-off', run: () => void hideTake(t.take, named.name, true, refresh) },
      ...(run && !t.hidden ? [{ label: t.runs.length > 1 ? `Delete (${t.runs.length} runs)` : 'Delete', icon: 'trash', danger: true, run: () => (deleting = itemsOf(t)) }] : []),
    ];
  }
  async function keepHere(t: Take, kept: boolean) {
    try {
      await app.here.shareTake(t.take, !kept);
      app.toast('ok', kept ? 'Paired devices do not see this project any more, and its edits run on this device alone' : 'Paired devices that may open the projects here see this one again, and its edits may use them');
      refresh();
    } catch (e) { app.error(e, 'Could not change who sees the project'); }
  }
  /** Devices whose projects are listed but cannot be changed now, one line each. */
  const notices = $derived(holders.filter((d) => d.takes.length && app.mesh.stop(d.device)).map((d) => ({
    id: d.device,
    text: d.state === 'offline' ? `${d.name} does not answer. Its projects are listed as last seen${d.seen ? ` ${ago(d.seen)}` : ''}.`
      : d.state === 'closed' ? `Rushes is not open on ${d.name}. Open it there to work on its projects.`
      : d.state === 'not_shared' ? `${d.name} is not shared now, so its projects cannot be opened.`
      : `${d.name} runs another release of Rushes${d.version ? ` (${d.version})` : ''}: you can look at its projects, not change them. ${updateText(d)}`,
  })));
  const questions = $derived(app.mesh.ask.filter((p) => !app.mesh.later.includes(p.id)));
  const canSelect = $derived(!!app.hereCaps.projects && !!takes?.some((t) => t.runs.length));
  const listMenu = $derived([
    ...(canSelect ? [{ label: selecting ? 'Stop selecting' : 'Select', icon: 'check', run: () => (selecting ? stopSelecting() : (selecting = true)) }] : []),
    ...(app.hereCaps.example && !hasSample ? [{ label: 'Try the example', icon: 'film', run: () => void tryExample() }] : []),
    ...(app.hereCaps.setup ? [{ label: 'Set up Rushes', icon: 'rerun', run: () => app.go({ view: 'setup', take: null }) }] : []),
  ]);
  onMount(() => commands.register([
    { id: 'projects.select-all', title: 'Select every project', group: 'Projects', keys: 'Mod+A', icon: 'check', aliases: ['multi-select', 'delete several'], when: () => !behind && canSelect, run: () => selectAll() },
    { id: 'projects.select-done', title: 'Stop selecting projects', group: 'Projects', keys: 'Escape', unlisted: true, when: () => !behind && selecting && !deleting, run: () => stopSelecting() },
  ]));

  // Footage dropped on the list starts a project with it.
  let over = $state(false);
  const canDrop = $derived(!behind && !!app.hereCaps.new_take && !!app.hereCaps.upload);
  const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files');
  function dragOver(e: DragEvent) { if (!canDrop || !hasFiles(e)) return; e.preventDefault(); over = true; }
  function drop(e: DragEvent) {
    if (!canDrop || !hasFiles(e)) return;
    e.preventDefault(); over = false;
    void projectFromFiles([...(e.dataTransfer?.files ?? [])]);
  }
  const newKeys = $derived(commands.shown('project.new', 'Mod+N'));
</script>

{#snippet trailing()}
  {#if pool.length && listMenu.length}<ProjectMenu label="List options" items={listMenu} down />{/if}
  {#if app.hereCaps.new_take && pool.length}<button class="btn" class:primary={!behind} data-command="project.new" title="New project ({newKeys})" onclick={() => app.go({ view: 'new', take: null })}><Icon name="plus" />New project</button>{/if}
{/snippet}
{#snippet status({ state, stop }: Row)}
  {#if stop}<span class="state idle" title={stop.text}><Icon name={stop.look ? 'eye' : 'cloud'} size={12} /><span data-testid="project-status">{stop.short}</span></span>{:else}<span class="state {stateTone(state.kind)}"><i class="dot" aria-hidden="true"></i><span data-testid="project-status">{state.label}</span></span>{/if}
{/snippet}
{#snippet title(r: Row, i: number)}
  <h2 id="take-{i}" title={r.named.name}>{r.named.name}</h2>{#if r.named.untitled && r.run}<span class="untitled" title="Rushes names the project after the video's title once it has one">Untitled</span>{/if}
{/snippet}
{#snippet meta(r: Row)}
  <p class="meta">{#if r.on}<span class="on" title="On {r.on.name}"><Icon name="monitor" size={12} /><span class="sr-only">On </span>{r.on.name}</span>{' · '}{:else if r.t.kept}<span class="on" title="Paired devices do not see this project, and its edits run on this device alone"><Icon name="lock" size={12} />Only here</span>{' · '}{/if}{#if !r.named.untitled}<span class="take-id">{r.t.take}{' · '}</span>{/if}{metaText(r)}</p>
{/snippet}
{#snippet progress(r: Row)}
  {#if r.state.kind === 'running'}<div class="bar" role="progressbar" aria-label="Progress of {r.t.take}" aria-valuemin="0" aria-valuemax="100" aria-valuenow={r.state.progress === null ? undefined : Math.round(r.state.progress * 100)}><i style="width:{(r.state.progress ?? 0) * 100}%"></i></div>{/if}
{/snippet}
{#snippet pick(r: Row)}
  {#if selecting && !r.on}<label class="pick" title={r.t.runs.length ? '' : 'Nothing to delete: this project has not run'}><input type="checkbox" disabled={!r.t.runs.length} checked={selected.includes(r.t.take)} onchange={() => toggle(r.t.take)} aria-label="Select {r.named.name}" /></label>{/if}
{/snippet}
{#snippet actions(r: Row)}
  <button class="btn sm" disabled={starting === r.key || !can(r)} title={can(r) ? undefined : r.stop?.text} onclick={() => act(r)}>{r.state.action.label}</button>
  {#if r.state.kind === 'done' && can(r) && app.capsOf(r.on?.device).outputs}<button class="btn sm ghost" onclick={() => app.go({ view: 'outputs', take: r.t.take, profile: r.profile, device: r.on?.device })}>Outputs</button>{/if}
  {#if app.capsOf(r.on?.device).projects && !selecting && menuOf(r).length}<ProjectMenu label="More for {r.named.name}" items={menuOf(r)} />{/if}
{/snippet}

<Toolbar crumbs={[{ label: 'Projects' }]} {trailing} />
<!-- the row is there while the list loads: the cards do not move down when it has come -->
{#if pool.length || takes?.length || (takes === null && !failed)}
  <div class="display">
    <div class="filters" role="group" aria-label="Show">
      {#each HOME_FILTERS as f (f.id)}
        <button class="chip" aria-pressed={filter === f.id} data-filter={f.id} onclick={() => (filter = f.id)}>{f.label}{#if f.id !== 'all' && counts[f.id]}<span class="num n">{counts[f.id]}</span>{/if}</button>
      {/each}
      {#if app.hereCaps.projects && hiddenCount}<button class="chip" aria-pressed={showHidden} onclick={() => (showHidden = !showHidden)}><Icon name="eye-off" size={12} />Hidden<span class="num n">{hiddenCount}</span></button>{/if}
    </div>
    <span class="count num" aria-live="polite">{#if takes}{shown.length} {shown.length === 1 ? 'project' : 'projects'}{/if}</span>
    {#if holders.length}
      <label class="sort where"><span class="sr-only">Device</span>
        <select class="input" bind:value={device} data-testid="device-filter"><option value="all">All devices</option><option value="here">This device</option>{#each holders as d (d.device)}<option value={d.device}>{d.name}{app.mesh.stop(d.device) ? ` (${app.mesh.stop(d.device)!.short.toLowerCase()})` : ''}</option>{/each}</select>
      </label>
    {/if}
    <label class="sort"><span class="sr-only">Sort by</span>
      <select class="input" value={sort} onchange={(e) => setSort(e.currentTarget.value)}><option value="recent">Last run</option><option value="name">Name</option></select>
    </label>
    <div class="seg" role="group" aria-label="Layout">
      <button aria-pressed={layout === 'grid'} aria-label="Grid" title="Grid" onclick={() => setLayout('grid')}><Icon name="grid" size={14} /></button>
      <button aria-pressed={layout === 'list'} aria-label="List" title="List" onclick={() => setLayout('list')}><Icon name="list" size={14} /></button>
    </div>
  </div>
{/if}
<main class="home" class:over ondragover={dragOver} ondragleave={() => (over = false)} ondrop={drop}>
  {#if !behind}
    {#each questions.slice(0, 1) as p (p.id)}<MeshAsk pair={p} />{/each}
    {#each notices as n (n.id)}<p class="mesh-note" role="status" data-testid="mesh-line"><Icon name="cloud" size={14} />{n.text}</p>{/each}
  {/if}
  {#if takes === null && !failed}
    <div class="grid" aria-busy="true">{#each [0, 1, 2] as n (n)}<div class="card"><div class="ph skeleton"></div><div class="line skeleton"></div></div>{/each}</div>
  {:else if failed && takes === null}
    <EmptyState icon="warn" title={failed === 'away' ? 'Rushes is not reachable' : 'Your projects could not be loaded'}><p>{failed === 'away' ? 'Start Rushes again, then press Try again. Your projects are safe.' : 'Rushes is running but had a problem. Press Try again; if it stays, restart Rushes. Your projects are safe.'}</p><button class="btn" onclick={load}>Try again</button></EmptyState>
  {:else if !pool.length && takes?.length === 0 && behind}
    <!-- the first-run sheet lies over an empty shell -->
  {:else if !pool.length && takes?.length === 0}
    <section class="first enter" aria-labelledby="first-title">
      {#if app.hereCaps.new_take}
        <h1 id="first-title">Drop footage to start a project</h1>
        <p class="lede">Rushes makes a first edit and shows every decision, so you can change it.</p>
        <div class="ctas"><button class="btn" class:primary={!behind} data-command="project.new" onclick={() => app.go({ view: 'new', take: null })}><Icon name="plus" />New project</button></div>
        <p class="more">
          {#if app.hereCaps.example}<button class="btn ghost" disabled={trying} onclick={tryExample}>Open the example</button>{/if}
          {#if setup}<button class="btn ghost" onclick={() => app.go({ view: 'setup', take: null })}>Set up Rushes</button>{/if}
        </p>
      {:else}
        <h1 id="first-title">No projects yet</h1>
        <p class="lede">New projects cannot be made here. Put a folder with your footage into the projects folder; it then shows up in this list.</p>
      {/if}
      <p class="docs"><a href={FIRST_VIDEO_URL} target="_blank" rel="noopener noreferrer">Your first video</a> · <a href={DOCS_URL} target="_blank" rel="noopener noreferrer">Documentation</a></p>
    </section>
  {:else if takes}
    <h1 class="sr-only">Projects</h1>
    {#if !app.hereCaps.new_take}<p class="cap-note">Creating projects is not available on this server. Existing projects remain available.</p>{/if}
    {#if !shown.length}
      <p class="none">{filter === 'all' ? 'No project is on this device.' : 'No project is in this state.'} <button class="btn sm" onclick={() => { filter = 'all'; device = 'all'; }}>Show all</button></p>
    {:else if layout === 'grid'}
      <div class="grid" data-layout="grid">
        {#each shown as r, i (r.key)}
          <article class="card" class:picked={!r.on && selected.includes(r.t.take)} class:away={!!r.stop && !can(r)} data-device={r.on?.device} data-take={r.t.take} data-state={r.state.kind} aria-labelledby="take-{i}">
            {@render pick(r)}
            <SkimThumb take={r.t} device={r.on?.device} run={r.run} label="{r.state.action.label}: {r.named.name}" disabled={!can(r)} onclick={() => act(r)} />
            <div class="body">
              <div class="head">{@render title(r, i)}{@render status(r)}</div>
              {@render meta(r)}
              {@render progress(r)}
              {#if r.t.videos.length > 1 || r.t.sources?.length}<div class="sources"><SourceList sources={takeSources(r.t)} compact /></div>{/if}
            </div>
            <div class="actions">{@render actions(r)}</div>
          </article>
        {/each}
      </div>
    {:else}
      <div class="list" data-layout="list">
        {#each shown as r, i (r.key)}
          <article class="row" class:picked={!r.on && selected.includes(r.t.take)} class:away={!!r.stop && !can(r)} data-device={r.on?.device} data-take={r.t.take} data-state={r.state.kind} aria-labelledby="take-{i}">
            {@render pick(r)}
            <div class="small"><SkimThumb take={r.t} device={r.on?.device} run={r.run} label="{r.state.action.label}: {r.named.name}" disabled={!can(r)} onclick={() => act(r)} /></div>
            <div class="body"><div class="head">{@render title(r, i)}</div>{@render meta(r)}{@render progress(r)}</div>
            <div class="actions">{@render actions(r)}</div>
            {@render status(r)}
          </article>
        {/each}
      </div>
    {/if}
    {#if trash.length}
      <details class="trash">
        <summary>Recently deleted <span class="num">{trash.length}</span></summary>
        <ul>{#each trash as e (`${e.take}/${e.trash_id}`)}<li><span class="tn">{e.name}</span><span class="tm">{fmtBytes(e.bytes)} · {expiresText(e)}</span><button class="btn sm" onclick={() => restore(e)}><Icon name="undo" size={14} />Restore</button></li>{/each}</ul>
      </details>
    {/if}
  {/if}
  {#if over}<div class="dropping" aria-hidden="true"><p><Icon name="upload" size={20} />Drop to start a project with this footage</p></div>{/if}
</main>
{#if selecting}
  {@const picked = (takes ?? []).filter((t) => selected.includes(t.take))}
  <div class="select-bar popover" role="region" aria-label="Selected projects">
    <span class="num">{picked.length ? `${picked.length} selected` : 'Select projects to delete'}</span>
    <button class="btn" onclick={stopSelecting}>Cancel</button>
    <button class="btn danger" disabled={!picked.length} onclick={() => (deleting = picked.flatMap(itemsOf))}><Icon name="trash" />Delete…</button>
  </div>
{/if}
{#if renaming}{@const n = projectName(renaming.take, renaming.run)}<RenameDialog current={n.name} title={renaming.run.title ?? null} manual={n.source === 'manual'} onsave={saveName} oncancel={() => (renaming = null)} />{/if}
{#if deleting}<DeleteDialog items={deleting} onconfirm={confirmDelete} oncancel={() => (deleting = null)} />{/if}

<style>
  /* the display row: what is shown, in which order, as a grid or as rows */
  .display { flex: none; display: flex; align-items: center; gap: var(--s-5); height: 36px; padding: 0 var(--s-8); border-bottom: 1px solid var(--c-line); }
  .filters { display: flex; align-items: center; gap: var(--s-2); margin-right: auto; min-width: 0; overflow: auto hidden; scrollbar-width: none; }
  .chip { flex: none; border: 0; background: transparent; }
  .chip:hover { color: var(--c-text); }
  .chip:focus-visible { outline-offset: -2px; }
  .chip[aria-pressed='true'] { background: var(--c-hover); color: var(--c-text); }
  .chip .n { color: var(--c-faint); }
  .count { flex: none; color: var(--c-faint); font-size: var(--fs-sm); }
  .sort .input { height: var(--h-xs); padding: 0 var(--s-2); background: transparent; color: var(--c-muted); font-size: var(--fs-sm); }
  .where .input { max-width: 140px; text-overflow: ellipsis; }
  .sort .input:hover { color: var(--c-text); }
  .display .seg { height: var(--h-xs); padding: 0; background: transparent; }
  .display .seg > button { width: var(--h-xs); height: var(--h-xs); padding: 0; justify-content: center; }

  .home { position: relative; flex: 1; overflow: auto; padding: var(--s-6) var(--s-8) var(--s-11); }
  .cap-note, .none { color: var(--c-muted); margin: 0 0 var(--s-6); }
  .none { display: flex; align-items: center; gap: var(--s-5); margin-top: var(--s-6); }

  /* cards: no border and no fill until pointed at; the picture carries the card */
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: var(--s-6); margin: 0 calc(-1 * var(--s-4)); }
  .card { position: relative; display: flex; flex-direction: column; gap: var(--s-4); min-width: 0; padding: var(--s-4); border-radius: var(--r-md); background: var(--c-surface); transition: background-color var(--m-fast) var(--ease); }
  .card:hover, .card:focus-within { background: var(--c-raised); }
  .card.picked, .row.picked { background: var(--c-accent-soft); }
  .ph { aspect-ratio: 16 / 9; border-radius: var(--r-sm); }
  .line { height: 16px; }
  .body { min-width: 0; }
  .head { display: flex; align-items: center; gap: var(--s-4); min-width: 0; }
  h2 { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-md); line-height: var(--lh-md); font-weight: 550; }
  /* large text: a card's name and dates wrap instead of being cut */
  .card .body { container-type: inline-size; }
  @container (max-width: 14em) { .head { flex-wrap: wrap; } h2, .meta { overflow-wrap: anywhere; white-space: normal; } }
  .untitled { flex: none; color: var(--c-faint); font-size: var(--fs-sm); font-style: italic; }
  .meta { overflow: hidden; color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); text-overflow: ellipsis; white-space: nowrap; }
  .on { color: var(--c-muted); white-space: nowrap; }
  .on :global(svg) { margin-right: var(--s-2); vertical-align: -1px; }
  .away .small, .card.away > :global(.thumb) { opacity: 0.45; }
  .mesh-note { display: flex; align-items: center; gap: var(--s-4); margin: 0 0 var(--s-5); color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .mesh-note :global(svg) { flex: none; }
  .take-id { font-family: 'JetBrains Mono Variable', monospace; }
  /* the state: a dot and a word, not a pill */
  .state { flex: none; display: inline-flex; align-items: center; gap: var(--s-3); margin-left: auto; color: var(--c-muted); font-size: var(--fs-sm); white-space: nowrap; }
  .state .dot { width: 6px; height: 6px; }
  .state.run { color: var(--c-text); }
  .state.run .dot { background: var(--c-text); animation: pulse 1.6s var(--ease) infinite; }
  .state.ok .dot { background: var(--c-success); }
  .state.warn .dot { background: transparent; box-shadow: inset 0 0 0 1.5px var(--c-warning); }
  .state.ask .dot { background: var(--c-text); }
  .bar { height: 2px; margin-top: var(--s-3); border-radius: var(--r-xs); background: var(--c-line); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--c-text); transition: width var(--m-base) var(--ease); }
  .sources { margin-top: var(--s-4); }
  .actions { display: flex; align-items: center; gap: var(--s-2); }
  .card .actions { margin-top: auto; }

  /* rows: 56 px, the actions appear on the row that is pointed at or holds the focus */
  .list { margin: 0 calc(-1 * var(--s-4)); }
  .row { position: relative; display: flex; align-items: center; gap: var(--s-5); height: 56px; padding: 0 var(--s-4); border-radius: var(--r-sm); }
  .row + .row::before { content: ''; position: absolute; left: var(--s-4); right: var(--s-4); top: 0; height: 1px; background: var(--c-line); }
  .row:hover, .row:focus-within { background: var(--c-raised); }
  .small { flex: none; width: 80px; }
  .small :global(.thumb) { border-radius: var(--r-xs); }
  .row .body { flex: 1; }
  .row .actions { flex: none; opacity: 0; }
  .row:hover .actions, .row:focus-within .actions { opacity: 1; }
  .row .state { width: 132px; margin-left: 0; }
  .row .bar { position: absolute; left: calc(80px + var(--s-4) + var(--s-5)); right: var(--s-4); bottom: 4px; margin: 0; }

  .pick { position: absolute; z-index: 2; top: var(--s-6); left: var(--s-6); display: grid; place-items: center; width: var(--h-sm); height: var(--h-sm); border-radius: var(--r-sm); background: var(--c-media-scrim); }
  .row .pick { position: static; flex: none; background: transparent; }
  .pick input { width: 16px; height: 16px; margin: 0; accent-color: var(--c-text); }
  .select-bar { position: fixed; z-index: 50; left: 50%; bottom: calc(var(--w-statusbar) + var(--s-6)); translate: -50% 0; display: flex; align-items: center; gap: var(--s-4); padding: var(--s-4) var(--s-4) var(--s-4) var(--s-6); }
  .select-bar .num { margin-right: var(--s-6); color: var(--c-muted); white-space: nowrap; }

  .trash { margin-top: var(--s-9); color: var(--c-muted); }
  .trash summary { display: inline-flex; align-items: center; gap: var(--s-4); }
  .trash summary .num { color: var(--c-faint); }
  .trash ul { list-style: none; margin: var(--s-4) 0 0; padding: 0; max-width: 720px; }
  .trash li { display: flex; align-items: center; gap: var(--s-6); padding: var(--s-4) 0; border-top: 1px solid var(--c-line); }
  .tn { flex: 1; min-width: 0; overflow: hidden; color: var(--c-text); text-overflow: ellipsis; white-space: nowrap; }
  .tm { font-size: var(--fs-sm); }

  /* nothing yet: one line, one action */
  .first { max-width: 560px; margin: 18vh auto 0; text-align: center; }
  .first h1 { font-size: var(--fs-3xl); line-height: var(--lh-3xl); font-weight: var(--fw-3xl); }
  .lede { margin: var(--s-4) auto var(--s-8); color: var(--c-muted); }
  .ctas, .more { display: flex; justify-content: center; gap: var(--s-4); flex-wrap: wrap; }
  .more { margin-top: var(--s-5); }
  .more .btn { color: var(--c-muted); }
  .more .btn:hover { color: var(--c-text); }
  .docs { margin-top: var(--s-10); color: var(--c-faint); font-size: var(--fs-sm); }
  .docs a { display: inline-block; color: var(--c-muted); }
  @media (pointer: coarse) { .docs a { padding-block: calc((var(--h-touch) - 1lh) / 2); } }
  .dropping { position: absolute; z-index: 20; inset: var(--s-4); display: grid; place-items: center; border: 1px dashed var(--c-line-strong); border-radius: var(--r-md); background: var(--c-smoke); pointer-events: none; }
  .dropping p { display: flex; align-items: center; gap: var(--s-4); padding: var(--s-4) var(--s-6); border-radius: var(--r-sm); background: var(--c-raised); color: var(--c-text); }

  @media (pointer: coarse) {
    .row { height: auto; min-height: 56px; flex-wrap: wrap; padding-top: var(--s-2); padding-bottom: var(--s-2); }
    .row .actions { opacity: 1; }
    .filters { gap: var(--s-4); }
    .display { height: auto; min-height: var(--h-touch); padding-top: var(--s-4); padding-bottom: var(--s-4); gap: var(--s-4); }
    .actions { gap: var(--s-4); }
  }
  @media (max-width: 600px) {
    .home { padding: var(--s-5) var(--s-6) var(--s-10); }
    .display { padding: 0 var(--s-6); }
    .count, .sort:not(.where) { display: none; }
    .grid { grid-template-columns: 1fr; }
    .first { margin-top: var(--s-9); }
    .first h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); }
    .row { height: auto; flex-wrap: wrap; padding: var(--s-4); }
    .row .body { flex: 1 1 60%; }
    .row .actions { opacity: 1; }
    .row .state { width: auto; margin-left: auto; }
    .card .actions .btn { flex: 1; }
  }
</style>
