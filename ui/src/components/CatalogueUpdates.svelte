<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  import { onMount } from 'svelte';
  import { bytes } from '../lib/noticeModel';
  import { tools } from '../lib/tools.svelte';
  import { offered } from '../lib/updateModel';
  import { updates } from '../lib/updates.svelte';
  import ThinBar from './ThinBar.svelte';

  const groups = [['plugin', 'Plugins'], ['model', 'Local models'], ['tool', 'Supporting programs']] as const;
  const list = $derived(updates.catalogue);
  const count = $derived(updates.offers.length);
  const size = $derived(updates.offers.reduce((sum, row) => sum + row.download_bytes, 0));
  const issue = $derived(updates.problem || list?.why);
  // The engine saves only the message. Keep signature and expiry warnings visible.
  const unavailable = $derived(issue === 'Rushes could not get the signed list. You can keep working.');
  const busy = $derived(updates.checkingCatalogue || updates.changing || tools.busy || updates.installingPart);
  // Model versions are often full file hashes. Keep them available while showing a short prefix.
  const hash = (v: string | null) => !!v && /^[a-f0-9]{40,64}$/i.test(v);
  const version = (v: string) => hash(v) ? v.slice(0, 12) : v;
  // Hardware and the command line can install model files while this page is closed.
  onMount(() => { if (updates.catalogue && !tools.busy) void updates.refreshCatalogue(); });
</script>

{#if issue && !unavailable}<p class="issue" role="status">{issue}</p>{/if}
{#if list}
  {@const revision = list.revision}
  <div class="summary set-row">
    <div class="set-what" role="status">
      <strong>{count ? count === 1 ? '1 update available' : `${count} updates available` : 'Installed on this computer'}{size ? ` · ${bytes(size)}` : ''}</strong>
      {#if unavailable}<small>The update list is unavailable right now. You can keep editing and check again later.</small>{/if}
      {#if list.checked}<small>Last verified list · {new Date(list.checked * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</small>
      {:else if !unavailable}<small>No verified list yet.</small>{/if}
      {#if !list.owner}<small>Only the owner can change these versions.</small>
      {:else if list.items.length}<small>Approved videos keep their versions.</small>{/if}
    </div>
    {#if count}
      <button class="btn primary" disabled={busy} onclick={() => tools.update('all', revision)}>Update all</button>
    {/if}
    {#if list.owner && updates.able && updates.standing.act?.id === 'install'}
      <button class="btn" disabled={busy || updates.connection.offline} onclick={() => updates.check()}>Check for updates</button>
    {/if}
  </div>
  {#if updates.checkingCatalogue && !updates.standing.progress}
    <ThinBar label="Checking updates" text="Checking the signed list of versions." />
  {/if}
  {#each groups as [kind, label]}
    {@const rows = list.items.filter(item => item.kind === kind)}
    {#if rows.length || kind !== 'tool'}
      <section aria-label={label}>
        <h3>{label}</h3>
        <div class="set-rows airy">
          {#each rows as item (item.id)}
            <div class="set-row item" role="group" aria-label={item.name}>
              <div class="set-what">
                <span>{#if kind === 'plugin'}<ProductLogo id={item.id} size={18} inline />{/if}{item.name}{#if item.installed} <span class="muted num" title={item.installed}>{version(item.installed)}</span>{/if}</span>
                {#if item.version && item.version !== item.installed}
                  <small class="num" title={item.version}>Tested version {version(item.version)}{item.download_bytes ? ` · ${bytes(item.download_bytes)} to download` : ''}</small>
                {/if}
                {#if item.notes}<small>{item.notes}</small>{/if}
                {#if item.reason}<small>{item.reason}</small>
                {:else if !item.installed}<small>Cannot verify this copy.</small>{/if}
                {#if hash(item.installed) || hash(item.version) || hash(item.previous)}
                  <details class="muted t-sm">
                    <summary>Full versions</summary>
                    {#if item.installed}<p>Installed · <code>{item.installed}</code></p>{/if}
                    {#if item.version && item.installed !== item.version}<p>Tested · <code>{item.version}</code></p>{/if}
                    {#if item.previous}<p>Previous · <code>{item.previous}</code></p>{/if}
                  </details>
                {/if}
                {#if item.pinned}<small>Keeping this version.</small>
                {:else if item.later}<small>Set aside for later.</small>{/if}
                {#if list.owner && (offered(item) || item.previous)}
                  <div class="actions">
                    {#if offered(item)}
                      <button class="btn sm ghost" disabled={busy} onclick={() => updates.prefer(item.id, 'later')}>Later</button>
                      <button class="btn sm ghost" disabled={busy} onclick={() => updates.prefer(item.id, 'keep')}>Keep this version</button>
                    {/if}
                    {#if item.previous}
                      <button class="btn sm ghost" disabled={busy} onclick={() => tools.update(item.id, revision, 'undo')}>Undo update</button>
                      <small title={item.previous}>Back to {version(item.previous)}</small>
                    {/if}
                  </div>
                {/if}
              </div>
              {#if list.owner && (item.pinned || item.later)}
                <button class="btn" disabled={busy} onclick={() => updates.prefer(item.id, 'resume')}>Show updates</button>
              {:else if list.owner && offered(item)}
                <button class="btn" disabled={busy} onclick={() => tools.update(item.id, revision)}>Update</button>
              {/if}
            </div>
          {:else}
            <small class="muted">No {label.toLowerCase()} installed on this computer.</small>
          {/each}
        </div>
      </section>
    {/if}
  {/each}
{/if}

<style>
  .issue { margin-block: var(--s-4); color: var(--c-danger); }
  .summary { border-top: 1px solid var(--c-line); padding-block: var(--s-5); }
  .summary .set-what { flex: 1; gap: var(--s-1); }
  .set-what { overflow-wrap: anywhere; }
  .num { margin-left: var(--s-2); }
  small.num { margin-left: 0; }
  section { margin: var(--s-6) 0; }
  .set-rows > small { margin-top: var(--s-2); }
  summary { width: fit-content; cursor: pointer; padding-block: var(--s-1); }
  code { user-select: all; }
  .actions { display: flex; align-items: center; gap: var(--s-1); flex-wrap: wrap; margin: var(--s-1) 0 0 calc(-1 * var(--s-4)); }
  .actions .btn { color: var(--c-muted); }
  .actions .btn:hover { color: var(--c-text); }
  @media (max-width: 600px) {
    .set-row { flex-wrap: wrap; gap: var(--s-3); }
    .set-what { flex: 1 1 180px; }
    .actions .btn, .set-row > .btn { min-height: var(--h-touch); }
  }
</style>
