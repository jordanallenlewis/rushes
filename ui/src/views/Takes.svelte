<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import type { Status, Take } from '../lib/types';
  import { ago, leadRun, runTime, type RunRow } from '../lib/runs';
  import { DOCS_URL, FIRST_VIDEO_URL, profileName, projectState, type ProjectState } from '../lib/home';
  import { takeSources } from '../lib/sources';
  import AppHeader from '../components/AppHeader.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Icon from '../components/Icon.svelte';
  import SourceList from '../components/SourceList.svelte';

  let takes = $state<Take[] | null>(null); let failed = $state(false); let starting = $state<string | null>(null); let trying = $state(false);
  let live = $state<Record<string, Status>>({}); let times = $state<Record<string, Record<string, number | null>>>({});
  async function load() {
    try {
      takes = await app.client.takes(); failed = false;
      for (const t of takes) { const r = leadRun(t.runs, times[t.take]); if (r?.running) app.client.status(t.take, r.profile).then((s) => (live[t.take] = s)).catch(() => undefined); }
    } catch (e) { failed = true; app.error(e, 'Could not list the projects'); }
  }
  onMount(() => { void load(); const timer = setInterval(load, 4000); return () => clearInterval(timer); });
  const asked = new Set<string>();
  $effect(() => { for (const t of takes ?? []) for (const r of t.runs as RunRow[]) { const k = `${t.take}/${r.profile}`; if (t.runs.length < 2 || typeof r.updated === 'number' || asked.has(k)) continue; asked.add(k); app.client.status(t.take, r.profile).then((s) => (times[t.take] = { ...times[t.take], [r.profile]: runTime(r, s) })).catch(() => undefined); } });
  const sorted = $derived([...(takes ?? [])].sort((a, b) => { const ar = leadRun(a.runs, times[a.take]); const br = leadRun(b.runs, times[b.take]); return Number(!!br?.running) - Number(!!ar?.running) || (runTime(br ?? {} as RunRow) ?? 0) - (runTime(ar ?? {} as RunRow) ?? 0) || a.take.localeCompare(b.take); }));
  const hasSample = $derived(!!takes?.some((t) => t.take === 'sample-take'));
  async function start(take: string, profile: string) { starting = take; try { await app.client.run(take, { profile }); app.go({ view: 'run', take, profile }); } catch (e) { app.error(e, `Could not start ${take}`); } finally { starting = null; } }
  function act(t: Take, run: RunRow | undefined, state: ProjectState) {
    const profile = run?.profile ?? 'talking-head';
    if (state.action.id === 'add' || state.action.id === 'start') return app.caps.new_take ? app.go({ view: 'new', take: t.take }) : undefined;
    if (state.action.id === 'watch') return app.go({ view: 'run', take: t.take, profile });
    if (state.action.id === 'review') return app.go({ view: 'review', take: t.take, profile });
    if (state.action.id === 'open') return app.go({ view: app.caps.outputs ? 'outputs' : 'review', take: t.take, profile });
    return void start(t.take, profile);
  }
  async function tryExample() { trying = true; try { const r = await app.client.example(); app.go({ view: 'new', take: r.take }); } catch (e) { app.error(e, 'Could not add the example'); } finally { trying = false; } }
  const thumb = (t: Take, p: string) => app.client.preview(t.take, p, 'out/thumbnail_1.jpg');
  function fallback(e: Event, t: Take, p: string) { const img = e.currentTarget as HTMLImageElement; const n = Number(img.dataset.fallback ?? 0); img.dataset.fallback = String(n + 1); if (!n) img.src = app.client.live(t.take, p, 'render', 0); else if (n === 1 && app.caps.source_media && t.videos[0]) img.src = app.client.poster(t.take, t.videos[0]); else img.style.visibility = 'hidden'; }
  const STEPS = [
    ['Add footage', 'Upload a recording or use files already in the project folder.'],
    ['Pick a profile', 'Choose the format, look and how much review you want.'],
    ['Review and export', 'Watch the work, review decisions and open the finished video.'],
  ];
</script>

<AppHeader current="projects" />
<main class="home">
  {#if takes === null && !failed}
    <div class="grid" aria-busy="true">{#each [0,1,2] as n (n)}<div class="card panel"><div class="thumb skeleton"></div><div class="line skeleton"></div></div>{/each}</div>
  {:else if failed && takes === null}
    <EmptyState icon="warn" title="Rushes is not reachable"><p>Start <span class="mono">rushes serve --open</span>, or check this page's address.</p><button class="btn retry" onclick={load}>Try again</button></EmptyState>
  {:else if takes?.length === 0}
    <section class="first enter" aria-labelledby="first-title">
      <h1 id="first-title">Turn raw footage into a finished video</h1>
      <p class="lede">Rushes edits a recording and shows every decision so you can change it.</p>
      {#if app.caps.new_take}
        <div class="ctas"><button class="btn primary" onclick={() => app.go({ view: 'new', take: null })}><Icon name="plus" />New project</button>{#if app.caps.example}<button class="btn" disabled={trying} onclick={tryExample}>Try the example</button>{/if}</div>
      {:else}<p class="cap-note">This server can list projects, but creating one in Studio is not available. Add a take folder under the served root.</p>{/if}
      <ol class="steps" aria-label="How it works">{#each STEPS as step, i}<li class="panel"><span class="num">{i + 1}</span><h2>{step[0]}</h2><p>{step[1]}</p></li>{/each}</ol>
      <p class="docs"><a href={FIRST_VIDEO_URL} target="_blank" rel="noopener noreferrer">Your first video</a> · <a href={DOCS_URL} target="_blank" rel="noopener noreferrer">Documentation</a></p>
    </section>
  {:else if takes}
    <div class="intro"><div><h1>Projects <span class="count num">{takes.length}</span></h1><p>Each project is a folder of footage.</p></div><div class="top-actions">{#if app.caps.example && !hasSample}<button class="btn" disabled={trying} onclick={tryExample}>Try the example</button>{/if}{#if app.caps.new_take}<button class="btn primary" onclick={() => app.go({ view: 'new', take: null })}><Icon name="plus" />New project</button>{/if}</div></div>
    {#if !app.caps.new_take}<p class="cap-note">Creating projects is not available on this server. Existing projects remain available.</p>{/if}
    <div class="grid">
      {#each sorted as t, i (t.take)}
        {@const run = leadRun(t.runs, times[t.take])}{@const state = projectState(t.videos.length, run, live[t.take])}{@const profile = run?.profile ?? 'talking-head'}
        <article class="card panel enter" data-take={t.take} data-state={state.kind} aria-labelledby="take-{i}">
          <button class="thumb" aria-label="{state.action.label}: {t.take}" disabled={(state.action.id === 'add' || state.action.id === 'start') && !app.caps.new_take} onclick={() => act(t, run, state)}>
            <span class="placeholder"><Icon name={t.videos.length ? 'film' : 'folder'} size={22} /></span>
            {#if run && run.status !== 'none'}<img src={thumb(t, run.profile)} alt="" loading="lazy" onerror={(e) => fallback(e, t, run.profile)} />{:else if app.caps.source_media && t.videos[0]}<img src={app.client.poster(t.take, t.videos[0])} alt="" loading="lazy" onerror={(e) => ((e.currentTarget as HTMLImageElement).style.visibility = 'hidden')} />{/if}
          </button>
          <div class="meta"><div class="head"><h2 id="take-{i}">{t.take}</h2><span class="badge {state.kind}" data-testid="project-status">{state.label}</span></div><p>{t.videos.length} file{t.videos.length === 1 ? '' : 's'}{#if t.profiles.length}{` · ${t.profiles.map(profileName).join(', ')}`}{/if}{#if run && runTime(run)}{` · ${ago(runTime(run))}`}{/if}</p>{#if state.kind === 'running'}<progress max="1" value={state.progress ?? undefined} aria-label="Progress of {t.take}"></progress>{/if}{#if t.videos.length > 1 || t.sources?.length}<div class="sources"><SourceList sources={takeSources(t)} compact /></div>{/if}</div>
          <div class="actions"><button class="btn" disabled={starting === t.take || ((state.action.id === 'add' || state.action.id === 'start') && !app.caps.new_take)} onclick={() => act(t, run, state)}>{state.action.label}<Icon name="next" /></button>{#if state.kind === 'done'}<button class="btn ghost" onclick={() => app.go({ view: 'review', take: t.take, profile })}>Review</button>{/if}</div>
        </article>
      {/each}
    </div>
  {/if}
</main>

<style>
  .home { flex: 1; overflow: auto; padding: var(--s-24) var(--s-32) var(--s-48); }
  .intro { display: flex; align-items: end; justify-content: space-between; gap: var(--s-16); margin-bottom: var(--s-24); }
  .intro h1 { display: flex; align-items: center; gap: var(--s-8); font-size: var(--fs-2xl); }
  .intro p, .lede, .card p { color: var(--c-muted); }
  .count, .badge { border: 1px solid var(--c-line); border-radius: var(--r-pill); background: var(--c-raised); color: var(--c-muted); font-size: var(--fs-sm); padding: 2px var(--s-8); }
  .top-actions, .ctas { display: flex; gap: var(--s-8); flex-wrap: wrap; }
  .cap-note { color: var(--c-muted); margin: 0 0 var(--s-16); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: var(--s-16); }
  .card { padding: var(--s-8); display: flex; flex-direction: column; gap: var(--s-8); min-width: 0; }
  .thumb { position: relative; aspect-ratio: 16/9; border: 0; padding: 0; overflow: hidden; border-radius: var(--r-md); background: var(--c-raised); cursor: pointer; }
  .thumb:disabled { cursor: default; }.thumb img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }.placeholder { position: absolute; inset: 0; display: grid; place-items: center; color: var(--c-faint); }
  .meta { padding: var(--s-4); }.head { display: flex; align-items: center; gap: var(--s-8); }.head h2 { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-lg); }
  .badge.running { color: var(--c-running); }.badge.done { color: var(--c-success); }.badge.stopped { color: var(--c-warning); }.badge.review { color: var(--c-info); }
  progress { width: 100%; height: 5px; margin-top: var(--s-8); accent-color: var(--c-running); }.sources { margin-top: var(--s-8); }.actions { display: flex; gap: var(--s-8); padding: var(--s-4); }.line { height: 16px; margin: var(--s-8); }
  .first { max-width: 1040px; margin: var(--s-48) auto; text-align: center; }.first h1 { font-size: var(--fs-3xl); }.lede { margin: var(--s-8) auto var(--s-24); font-size: var(--fs-lg); }.ctas { justify-content: center; }.steps { list-style: none; padding: 0; margin: var(--s-48) 0 var(--s-24); display: grid; grid-template-columns: repeat(3,1fr); gap: var(--s-16); text-align: left; }.steps li { padding: var(--s-24); }.steps .num { color: var(--c-faint); }.steps h2 { margin: var(--s-8) 0; font-size: var(--fs-lg); }.steps p { color: var(--c-muted); }.docs a { color: var(--c-text); }.retry { margin-top: var(--s-16); }
  @media (max-width: 600px) { .home { padding: var(--s-16); }.intro { align-items: stretch; flex-direction: column; }.top-actions .btn { flex: 1; }.grid, .steps { grid-template-columns: 1fr; }.first { margin: var(--s-24) auto; }.first h1 { font-size: var(--fs-2xl); }.steps { margin-top: var(--s-32); }.card { width: 100%; }.actions .btn { flex: 1; } }
</style>
