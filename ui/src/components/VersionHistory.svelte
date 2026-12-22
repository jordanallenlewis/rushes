<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { fmtTime } from '../lib/runModel';
  import type { Version, VersionCompare } from '../lib/types';
  import ConfirmDialog from './ConfirmDialog.svelte';

  // Every rendered version of the project (#43): pick two to play side by side, or go back to one. Going back restores
  // that version's edits and outputs as a new version; no version is ever deleted, so going forward is the same.
  let { take, profile, versions, onreverted }: { take: string; profile: string; versions: Version[]; onreverted?: () => void } = $props();

  let picked = $state<number[]>([]);
  let compared = $state<VersionCompare | null>(null);
  let busy = $state(false);
  let asking = $state<Version | null>(null);
  const newest = $derived(versions.at(-1)?.n ?? null);

  function toggle(n: number) {
    picked = picked.includes(n) ? picked.filter((x) => x !== n) : [...picked, n].slice(-2);
  }
  async function compare() {
    if (picked.length !== 2) return;
    const [a, b] = [...picked].sort((x, y) => x - y);
    busy = true;
    try { compared = await app.client.compareVersions(take, profile, a, b); }
    catch (e) { app.error(e, 'Could not compare the versions'); }
    finally { busy = false; }
  }
  async function revert(v: Version) {
    asking = null;
    busy = true;
    try {
      const r = await app.client.revertVersion(take, profile, v.n);
      app.toast('ok', r.turn.summary);
      compared = null;
      picked = [];
      onreverted?.();
    } catch (e) { app.error(e, `Could not go back to version ${v.n}`); }
    finally { busy = false; }
  }
  const media = (v: Version) => {
    const main = v.outputs.find((o) => o.kind === 'main');
    return main ? app.client.preview(take, profile, `${v.version}/${main.path}`) : null;
  };
  const figures = (v: Version) => {
    const main = v.outputs.find((o) => o.kind === 'main');
    return main ? [main.duration_s != null ? fmtTime(main.duration_s) : null, main.aspect].filter(Boolean).join(' · ') : '';
  };
</script>

<section class="versions" aria-label="Versions">
  <h3 class="label">Versions</h3>
  {#if !versions.length}
    <p class="quiet">Each run that renders keeps a version here.</p>
  {:else}
    <ol class="list">
      {#each [...versions].reverse() as v (v.n)}
        <li>
          <label><input type="checkbox" checked={picked.includes(v.n)} onchange={() => toggle(v.n)} aria-label="Pick version {v.n} to compare" />
            <b>Version {v.n}</b>{#if v.n === newest}<span class="now">current</span>{/if}</label>
          <p>{v.summary}</p>
          <small class="num">{figures(v)}{v.run ? ` · run ${v.run}` : ''}</small>
          {#if v.n !== newest}<button class="btn sm" disabled={busy} onclick={() => (asking = v)}>Go back to this</button>{/if}
        </li>
      {/each}
    </ol>
    <button class="btn sm" disabled={busy || picked.length !== 2} onclick={compare}>Compare the two picked</button>
  {/if}
  {#if compared}
    <div class="compare" role="region" aria-label="Version {compared.a.n} beside version {compared.b.n}">
      {#each [compared.a, compared.b] as v (v.n)}
        <figure>
          <!-- svelte-ignore a11y_media_has_caption (the version's captions are burned in or in its own files) -->
          {#if media(v)}<video src={media(v)} controls preload="metadata" aria-label="Main cut of version {v.n}"></video>{:else}<p class="quiet">No main cut in this version.</p>{/if}
          <figcaption><b>Version {v.n}</b> {figures(v)}</figcaption>
        </figure>
      {/each}
      <p class="diff">{compared.edits_changed.length ? `Edits that differ: ${compared.edits_changed.join(', ')}` : 'Same edits.'}</p>
    </div>
  {/if}
</section>
{#if asking}
  <ConfirmDialog title="Go back to version {asking.n}?" message="Its edits and outputs replace the current ones. The current version stays in the list, so you can come back to it." confirmLabel="Go back" cancelLabel="Keep the current one" onconfirm={() => revert(asking!)} oncancel={() => (asking = null)} />
{/if}

<style>
  .versions { display: flex; flex-direction: column; gap: var(--s-4); }
  .quiet { color: var(--c-muted); font-size: var(--fs-sm); }
  .list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-4); }
  .list li { display: grid; gap: var(--s-2); padding: var(--s-4); border: 1px solid var(--c-line); border-radius: var(--r-sm); }
  .list label { display: flex; align-items: center; gap: var(--s-4); }
  .list p { color: var(--c-muted); font-size: var(--fs-sm); }
  .list small { color: var(--c-faint); font-size: var(--fs-sm); }
  .list .btn { justify-self: start; }
  .now { color: var(--c-success); font-size: var(--fs-sm); }
  .compare { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s-4); }
  .compare figure { margin: 0; display: grid; gap: var(--s-2); }
  .compare video { width: 100%; aspect-ratio: 16 / 9; background: var(--c-raised); border-radius: var(--r-sm); }
  .diff { grid-column: 1 / -1; color: var(--c-muted); font-size: var(--fs-sm); }
  @media (max-width: 699px) { .compare { grid-template-columns: 1fr; } }
</style>
