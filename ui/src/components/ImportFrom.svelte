<script lang="ts">
  // Footage that the server fetches itself from a place the person keeps files in (capabilities.imports). The server
  // says which places it has; a button opens its window there, and the copies are listed here until the file is in the
  // project. The server does the copying, so this page can be closed and opened again.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { fmtBytes } from '../lib/home';
  import { IMPORT_PLACES, copying, copySays, hereSays, type HereFile, type ImportFile, type ImportPlace } from '../lib/imports';
  import Icon from './Icon.svelte';

  const client = app.client; // of the device this project is on, also when the page has moved on meanwhile

  let { take, busy = $bindable(false), onannounce, onarrived }: { take: string; busy?: boolean; onannounce: (text: string) => void; onarrived: () => void } = $props();
  let places = $state<ImportPlace[]>([]);
  let files = $state<ImportFile[]>([]);
  let here = $state<HereFile[]>([]);
  let taking = $state(''); // the one that is being put into the project
  const shown = $derived(files.filter((f) => f.state !== 'done'));
  const live = $derived(files.some(copying));
  $effect(() => { busy = live; });

  const nameOf = (f: ImportFile) => f.name ?? 'Your file';
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;
  let asked = 0; // only the newest answer counts
  let watchUntil = 0; // a window is open: look for its file until then

  async function look() {
    clearTimeout(timer);
    const mine = ++asked;
    try {
      const got = await client.imports(take);
      if (stopped || mine !== asked) return;
      const before = new Map(files.map((f) => [f.id, f.state]));
      const first = !places.length && !files.length;
      places = got.sources.filter((s): s is ImportPlace => s in IMPORT_PLACES);
      files = got.files;
      here = got.here ?? [];
      if (files.some((f) => !before.has(f.id))) watchUntil = 0;
      let arrived = false;
      for (const f of files) {
        if (first || before.get(f.id) === f.state) continue;
        if (f.state === 'done') { arrived = true; onannounce(`${nameOf(f)} is in the project`); }
        else if (f.state === 'failed') onannounce(`${nameOf(f)} was not copied. ${f.message ?? ''}`);
      }
      if (arrived) onarrived();
    } catch { /* what is shown stays; the next look tries again */ }
    if (!stopped && mine === asked && (live || Date.now() < watchUntil)) timer = setTimeout(look, document.hidden ? 8000 : 2000);
  }

  function choose(place: ImportPlace) {
    // Straight from the click, or the browser holds the window back.
    const w = window.open(client.importUrl(take, place), '_blank', 'popup,width=1060,height=760');
    if (!w) { app.toast('error', `The ${IMPORT_PLACES[place]} window could not open`, 'Allow pop-ups for this page in your browser, then try again.'); return; }
    watchUntil = Date.now() + 30 * 60_000;
    void look();
  }

  let row = $state<HTMLElement | null>(null);
  async function drop(f: ImportFile) {
    const was = copying(f);
    row?.querySelector<HTMLElement>('button')?.focus(); // its own button is about to go
    try {
      await client.dropImport(f.id);
      files = files.filter((x) => x.id !== f.id);
      if (was) onannounce(`Stopped copying ${nameOf(f)}`);
    } catch (e) { app.error(e, was ? `Could not stop copying ${nameOf(f)}` : `Could not remove ${nameOf(f)} from the list`); }
    void look();
  }
  async function use(f: HereFile) {
    if (taking) return;
    taking = f.id;
    try {
      await client.useImport(take, f.id);
      onannounce(`${f.name} is in the project`);
      onarrived();
    } catch (e) { app.error(e, `Could not use ${f.name}`); }
    taking = '';
    void look();
  }
  function again(f: ImportFile) { choose(f.source); void drop(f); }

  onMount(() => {
    void look();
    const back = () => { if (!document.hidden) void look(); };
    window.addEventListener('focus', back);
    // The place's window tells when it is through, whatever came of it; it shows its own words for a refusal.
    const told = new BroadcastChannel('rushes-import');
    told.onmessage = () => { watchUntil = Date.now() + 10_000; void look(); };
    document.addEventListener('visibilitychange', back);
    return () => { stopped = true; clearTimeout(timer); told.close(); window.removeEventListener('focus', back); document.removeEventListener('visibilitychange', back); };
  });
</script>

{#if places.length || shown.length || here.length}
  <div class="import" role="group" aria-label="Footage kept online">
    {#if places.length}<div class="from" bind:this={row}><span>Or choose from</span>{#each places as place (place)}<button class="btn" onclick={() => choose(place)}>{IMPORT_PLACES[place]}<Icon name="external" /><span class="sr-only">(opens a new window)</span></button>{/each}</div>{/if}
    {#if shown.length}
      <ul data-testid="imports">
        {#each shown as f (f.id)}
          <li data-state={f.state}>
            <div class="what"><b title={nameOf(f)}>{nameOf(f)}</b><span class:bad={f.state === 'failed'}>{f.state === 'failed' ? f.message ?? 'It was not copied. Choose the file again.' : copySays(f, fmtBytes)}</span></div>
            <div class="acts">
              {#if copying(f)}<button class="btn ghost" aria-label="Cancel copying {nameOf(f)}" onclick={() => drop(f)}>Cancel</button>
              {:else}{#if places.includes(f.source)}<button class="btn" aria-label="Choose again instead of {nameOf(f)}" onclick={() => again(f)}>Choose again</button>{/if}<button class="btn ghost" aria-label="Remove {nameOf(f)} from this list" onclick={() => drop(f)}>Remove</button>{/if}
            </div>
            {#if f.state === 'moving' && f.bytes}<progress max={f.bytes} value={f.moved} aria-label="Copying {nameOf(f)}"></progress>{/if}
          </li>
        {/each}
      </ul>
      {#if live}<p>You can close this page. The copy goes on without it.</p>{/if}
    {/if}
    {#if here.length}
      <h3>Already in your account</h3>
      <ul data-testid="here">
        {#each here as f (f.id)}
          <li><div class="what"><b title={f.name}>{f.name}</b><span>{hereSays(f, fmtBytes)}</span></div><div class="acts"><button class="btn" aria-label="Use {f.name}" disabled={!!taking} onclick={() => use(f)}>Use this</button></div></li>
        {/each}
      </ul>
    {/if}
  </div>
{/if}

<style>
  h3 { margin: var(--s-4) 0 0; font-size: var(--fs-md); }
  .import { display: grid; gap: var(--s-4); min-width: 0; container-type: inline-size; }
  .from { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-4); }.from > span, p { color: var(--c-muted); }
  ul { display: grid; list-style: none; padding: 0; margin: 0; border: 1px solid var(--c-line); border-radius: var(--r-sm); }
  li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: var(--s-3) var(--s-4); padding: var(--s-4) var(--s-6); }li + li { border-top: 1px solid var(--c-line); }
  .what { display: grid; min-width: 0; }.what b { overflow: hidden; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }.what span { color: var(--c-muted); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; }.what .bad { color: var(--c-text); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-4); }
  progress { grid-column: 1 / -1; width: 100%; accent-color: var(--c-text); }
  @container (max-width: 520px) { .from > span { flex-basis: 100%; }.from .btn { flex: 1; justify-content: center; }li[data-state='failed'] { grid-template-columns: minmax(0, 1fr); } }
</style>
