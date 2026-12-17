<script lang="ts">
  // Confirm deleting projects (#257): names each one and the disk space they take (a dry run asks serve), says the
  // footage stays and that the delete can be undone for a week. A take with a running run is listed and left out whole:
  // a project is deleted all or nothing, never only its idle runs.
  import { onMount } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { fmtBytes, profileName } from '../lib/home';
  import { freesText, splitDelete } from '../lib/projects';
  import { groupTargets, type DeleteItem, type DeleteTarget } from '../lib/projectActions';

  let { items, onconfirm, oncancel }: { items: DeleteItem[]; onconfirm: (targets: DeleteTarget[], hide: boolean) => void; oncancel: () => void } = $props();
  let hide = $state(false);
  let sizes = $state<Record<string, number>>({});
  let sized = $state(false);
  let dialog: HTMLDivElement;
  let cancel: HTMLButtonElement;
  const split = $derived(splitDelete(items));
  const go = $derived(split.go);
  const busy = $derived(split.held);
  const total = $derived(sized ? go.reduce((n, i) => n + (sizes[`${i.take}/${i.profile}`] ?? 0), 0) : null);
  const targets = $derived(groupTargets(go));
  const heading = $derived(go.length === 1 ? `Delete ${go[0].name}?` : `Delete ${go.length} projects?`);

  onMount(() => {
    const opener = document.activeElement as HTMLElement | null;
    cancel.focus();
    void (async () => {
      for (const t of targets) {
        try {
          const d = await app.client.deleteProjects(t.take, t.profiles, { dry_run: true });
          for (const p of d.projects) sizes[`${t.take}/${p.profile}`] = p.bytes;
        } catch { /* sizes stay unknown; the delete itself reports any problem */ }
      }
      sized = true;
    })();
    return () => requestAnimationFrame(() => opener?.isConnected && opener.focus());
  });
  function key(e: KeyboardEvent) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); oncancel(); return; }
    if (e.key !== 'Tab') return;
    const all = [...dialog.querySelectorAll<HTMLElement>('button:not([disabled])')];
    const i = all.indexOf(document.activeElement as HTMLElement);
    all[e.shiftKey ? (i <= 0 ? all.length - 1 : i - 1) : (i === all.length - 1 ? 0 : i + 1)]?.focus();
    e.preventDefault();
  }
</script>

<div class="backdrop" role="presentation" onmousedown={(e) => e.currentTarget === e.target && oncancel()}>
  <div class="confirm panel" bind:this={dialog} role="alertdialog" tabindex="-1" aria-modal="true" aria-labelledby="delete-title" aria-describedby="delete-what" onkeydown={key}>
    <h2 id="delete-title">{go.length ? heading : 'Nothing to delete yet'}</h2>
    <div id="delete-what">
      {#if go.length > 1 || busy.length}
        <ul class="list">
          {#each go as i (`${i.take}/${i.profile}`)}<li><span class="n">{i.name}<small>{profileName(i.profile)}</small></span><span class="size num">{sizes[`${i.take}/${i.profile}`] != null ? fmtBytes(sizes[`${i.take}/${i.profile}`]) : ''}</span></li>{/each}
          {#each busy as i (`${i.take}/${i.profile}`)}<li class="busy"><span class="n">{i.name}<small>{profileName(i.profile)}</small></span><span class="size">{i.running ? 'Running: stop it first' : 'Kept: a run of this take is running'}</span></li>{/each}
        </ul>
      {/if}
      {#if go.length}
        <p class="frees" data-testid="delete-frees">{#if total === null}Measuring the disk space…{:else}{freesText(total)} of renders and working files.{/if}</p>
        <p>The footage is kept. You can undo this for 7 days.</p>
        <label class="also"><input type="checkbox" bind:checked={hide} />Also remove from the project list <small>(bring it back with the Hidden filter)</small></label>
      {:else}<p>Stop the running project first, then delete it.</p>{/if}
    </div>
    <div class="actions">
      <button class="btn" bind:this={cancel} onclick={oncancel}>Cancel</button>
      <button class="btn danger" disabled={!go.length} onclick={() => onconfirm(targets, hide)}>{go.length > 1 ? `Delete ${go.length} projects` : 'Delete project'}</button>
    </div>
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; z-index: 100; display: grid; place-items: center; padding: var(--s-16); background: color-mix(in srgb, var(--c-bg) 78%, transparent); }
  .confirm { width: min(500px, 100%); padding: var(--s-24); box-shadow: var(--e-3); }
  h2 { font-size: var(--fs-xl); line-height: var(--lh-xl); overflow-wrap: anywhere; }
  p { margin-top: var(--s-8); color: var(--c-muted); }
  .frees { color: var(--c-text); }
  .list { list-style: none; margin: var(--s-16) 0 0; padding: 0; max-height: 240px; overflow: auto; border: 1px solid var(--c-line); border-radius: var(--r-md); }
  .list li { display: flex; gap: var(--s-8); justify-content: space-between; padding: var(--s-8) var(--s-12, 12px); border-top: 1px solid var(--c-line); }
  .list li:first-child { border-top: 0; }
  .n small { margin-left: var(--s-8); color: var(--c-faint); font-size: var(--fs-xs); }
  .n { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .size { flex: none; color: var(--c-muted); font-size: var(--fs-sm); }
  .also { display: flex; align-items: baseline; gap: var(--s-8); margin-top: var(--s-16); color: var(--c-text); cursor: pointer; }
  .also small { color: var(--c-muted); }
  .also input { accent-color: var(--c-accent); }
  .busy .n { color: var(--c-muted); }
  .busy .size { color: var(--c-warning); }
  .actions { display: flex; justify-content: flex-end; gap: var(--s-8); margin-top: var(--s-24); }
</style>
