<script lang="ts">
  import ProductLogo from './ProductLogo.svelte';
  import { onMount, tick } from 'svelte';
  import { app } from '../lib/app.svelte';
  import { ApiError } from '../lib/api';
  import { amount, type HubAction, type HubResult, type HubStatus, type HubTarget, type ModelRow } from '../lib/localModels';
  import Icon from './Icon.svelte';
  import HubSignIn from './HubSignIn.svelte';
  import ThinBar from './ThinBar.svelte';

  let { profile, rows, locked, onbusy, onpass }: {
    profile: string; rows: ModelRow[]; locked: boolean;
    onbusy: (busy: boolean) => void; onpass: (result: HubStatus) => Promise<void>;
  } = $props();
  const uid = $props.id();
  const memory = (bytes: number) => +(bytes / 1024 ** 3).toFixed(2) + ' GB';
  let dialog: HTMLDialogElement;
  let searchBox = $state<HTMLInputElement>();
  let heading: HTMLHeadingElement;
  let view = $state<'' | 'search' | 'confirm' | 'progress'>('');
  let job = $state('');
  let query = $state('');
  let submitted = $state('');
  let results = $state.raw<HubResult[]>([]);
  let cursor = $state('');
  let message = $state('');
  let error = $state('');
  let disconnected = $state(false);
  let searching = $state(false);
  let sending = $state(false);
  let selected = $state.raw<{ item: HubResult; target: HubTarget }>();
  let status = $state.raw<HubStatus>({ state: 'idle', message: '' });
  let accepted = $state('');
  let closed = false;
  let timer: ReturnType<typeof setTimeout>;
  let read = 0;
  let searchId = 0;
  const incoming = $derived(status.state === 'review' && status.review);
  const active = $derived(!!status.active || !!incoming);
  const transfer = $derived(status.state === 'downloading' || status.state === 'paused');
  const title = $derived(rows.find(row => row.job === (view === 'progress' ? status.job : job))?.title);
  const topic = $derived(view === 'search' ? 'Find more on Hugging Face' : view === 'confirm' || incoming ? 'Review Hugging Face download'
    : status.state === 'signin' ? 'Hugging Face sign-in' : 'Hugging Face download');

  async function open(next: typeof view) {
    error = '';
    accepted = '';
    view = next;
    await tick();
    if (closed) return;
    if (!dialog.open) dialog.showModal();
    if (view === 'search') searchBox?.focus();
    else heading.focus();
  }

  export function browse(which: string) {
    job = which;
    query = '';
    selected = undefined;
    void open('search');
    void search();
  }

  async function search(more = false) {
    const id = ++searchId;
    searching = true;
    error = message = '';
    if (!more) {
      results = [];
      submitted = query.trim();
      cursor = '';
    }
    try {
      const page = await app.client.searchModels(profile, job, submitted, more ? cursor : undefined);
      if (closed || id !== searchId) return;
      results = [...results, ...page.results];
      cursor = page.cursor;
      message = page.message || (!results.length ? 'No matching models. Try a different name or author.' : '');
    } catch (e) {
      if (id === searchId) error = e instanceof ApiError && e.status ? e.message : 'Could not reach Hugging Face. Try again.';
    } finally {
      if (id === searchId) searching = false;
    }
  }

  // A control can overtake a status request. Never let a late reply restart a cancelled download.
  async function update(command: HubAction = { action: 'status' }) {
    const id = ++read;
    clearTimeout(timer);
    const polling = command.action === 'status';
    if (!polling) {
      error = '';
      sending = true;
    }
    try {
      const next = await app.client.hubModel(profile, command);
      if (closed || id !== read) return;
      const passed = next.state === 'passed' && (status.active || !polling);
      const newReview = next.state === 'review' && status.id !== next.id;
      disconnected = false;
      status = next;
      onbusy(!!next.active || next.state === 'review');
      if ((!polling || newReview) && view === 'confirm') await open('progress');
      if (passed) await onpass(next);
    } catch (e) {
      if (closed || id !== read) return;
      if (command.action === 'token') error = 'Could not use that token. Check its read access and try again.';
      else if (!polling) error = e instanceof ApiError && e.status ? e.message : 'Rushes lost the connection. Try again.';
      else if (status.active) disconnected = true;
    } finally {
      if (!closed && id === read) {
        sending = false;
        if (status.active || status.state === 'review' || app.caps.sharing) {
          timer = setTimeout(() => update(), status.active ? 1000 : 5000);
        }
      }
    }
  }

  function start(item: HubResult, target: HubTarget) {
    if (!target.can_install || sending) return;
    const { job, repo, revision, model, approval } = item;
    if (target.computer === 'local' && accepted !== approval) return;
    if (view === 'progress' && incoming && status.id) void update({ action: 'allow', id: status.id, approval });
    else void update({ action: 'install', job, repo, revision, model, approval, computer: target.computer });
  }
  function control(action: 'pause' | 'resume' | 'cancel' | 'retry') {
    if (status.id) void update({ action, id: status.id });
  }
  function check() {
    if (status.state === 'terms' && status.id && !sending) void update({ action: 'check', id: status.id });
  }

  onMount(() => {
    if (app.caps.local_models) void update();
    return () => { closed = true; clearTimeout(timer); };
  });
</script>

<svelte:window onfocus={check} />

{#snippet description(item: HubResult)}
  <div class="info">
    <div class="split">
      <h3>{item.name}</h3>
      <span class="num">{amount(item.size)}</span>
    </div>
    <p class="muted">By {item.author}{#if item.exporter && item.exporter !== item.author} · Exported by {item.exporter}{/if} · {item.licence}</p>
    <div class="meta t-sm">
      <a href={'https://huggingface.co/' + item.repo + '/tree/' + item.revision} target="_blank" rel="noopener noreferrer">{item.repo}<Icon name="external" size={13} /></a>
      <a href={'https://huggingface.co/' + item.repo + '/blob/' + item.revision + '/README.md'} target="_blank" rel="noopener noreferrer">Model card<Icon name="external" size={13} /></a>
      {#if item.gated}<span><Icon name="lock" size={14} />Needs access</span>{:else}<span>No sign-in needed</span>{/if}
    </div>
    <details>
      <summary>{item.files.length} {item.files.length === 1 ? 'file' : 'files'} · Pinned revision <span class="mono">{item.revision.slice(0, 10)}</span></summary>
      <div class="files">
        <p>Revision <span class="mono">{item.revision}</span></p>
        {#each item.files as file}
          <div>
            <p>{file.name} · {amount(file.size)}</p>
            <p class="mono muted">SHA-256 {file.sha256}</p>
          </div>
        {/each}
      </div>
    </details>
  </div>
{/snippet}

{#snippet computer(target: HubTarget)}
  <div class="computer">
    <strong>{target.where}</strong>
    <span class:warning={!target.can_install}>{target.mark}</span>
    {#if target.reason}<span class="muted">{target.reason}</span>{/if}
    {#if target.ram > 0 && !target.reason.startsWith('Needs')}
      <span class="muted">Needs {memory(target.ram)} of memory{target.graphics ? ' and ' + memory(target.graphics) + ' of graphics memory' : ''}.</span>
    {/if}
    {#if target.can_install}<span class="muted">{amount(target.free_after)} of space left after installation.</span>{/if}
  </div>
{/snippet}

{#snippet confirm(item: HubResult, target: HubTarget)}
  {@const local = target.computer === 'local'}
  {@render description(item)}
  <div class="destination">{@render computer(target)}</div>
  {#if local}
    <p>Rushes checks that the files match this revision. The checks cannot prove who made them or whether you have permission to use them.</p>
    <label class="agree"><input type="checkbox" checked={accepted === item.approval} onchange={e => accepted = e.currentTarget.checked ? item.approval : ''} />
      I accept the {item.licence} licence for these files.</label>
  {:else}
    <p>The owner of {target.where} reviews these files and their licence there. If the model needs a sign-in, it stays on that computer.</p>
  {/if}
  <div class="actions">
    {#if incoming}
      <button class="btn" disabled={sending} onclick={() => control('cancel')}>Not now</button>
    {:else}
      <button class="btn" disabled={sending} onclick={() => open('search')}>Back to results</button>
    {/if}
    <button class="btn primary" disabled={sending || !target.can_install || (local && (!accepted || accepted !== item.approval))}
      onclick={() => start(item, target)}>{incoming ? 'Allow this download' : local ? 'Install and try' : 'Send for review'}</button>
  </div>
{/snippet}

{#if status.signed_in}
  <div class="summary">
    <span><ProductLogo id="huggingface" size={18} inline />Hugging Face sign-in on this computer</span>
    <button class="btn sm" disabled={sending} onclick={() => update({ action: 'signout' })}>Sign out of Hugging Face</button>
  </div>
{/if}
{#if !view && error}<p role="alert">{error}</p>{/if}
{#if status.state !== 'idle'}
  <div class="summary">
    <div><strong><ProductLogo id="huggingface" size={18} inline />{incoming ? 'Review a Hugging Face download' : 'Hugging Face'}</strong>
      {#if !incoming && status.repo}<p>{status.repo}</p>{/if}
      <p class="muted t-sm">{status.message}</p>
    </div>
    <button class="btn sm" onclick={() => open('progress')}>{incoming ? 'Review' : 'Show details'}</button>
  </div>
{/if}
<dialog class="dialog" bind:this={dialog} aria-labelledby={uid} onkeydown={e => e.stopPropagation()} onclose={() => { view = ''; accepted = error = ''; }}>
  <header class="split">
    <div>
      <h2 class="t-xl" tabindex="-1" bind:this={heading} id={uid}><ProductLogo id="huggingface" size={22} />{topic}</h2>
      {#if title}<p class="muted">{title}</p>{/if}
    </div>
    <button class="btn ghost icon" aria-label="Close" onclick={() => dialog.close()}><Icon name="x" /></button>
  </header>
  {#if error}<p role="alert">{error}</p>{/if}
  {#if view === 'search'}
    <form onsubmit={e => { e.preventDefault(); void search(); }}>
      <input class="input" aria-label="Model name or author" placeholder="Model name or @author" type="search" spellcheck="false" autocomplete="off" bind:value={query} bind:this={searchBox} />
      <button class="btn primary" disabled={searching}><Icon name="search" size={14} />Search</button>
    </form>
    <p class="muted t-sm">Searches are anonymous. Your recordings and computer details stay private.</p>
    <div class="matches" aria-busy={searching}>
      {#each results as item}
        <article>
          {@render description(item)}
          {#each item.targets as target}
            <div class="split destination">
              {@render computer(target)}
              <button class="btn" disabled={locked || sending || !target.can_install}
                onclick={() => { selected = { item, target }; void open('confirm'); }}>
                {target.computer === 'local' ? 'Review download' : 'Review on ' + target.where}
              </button>
            </div>
          {/each}
        </article>
      {/each}
      {#if searching}<p role="status">Checking which models fit…</p>
      {:else if message}<p role="status">{message}</p>{/if}
      {#if cursor && submitted === query.trim()}<button class="btn more" disabled={searching} onclick={() => search(true)}>More results</button>{/if}
    </div>
  {:else if view === 'confirm' && selected}
    <div class="body">{@render confirm(selected.item, selected.target)}</div>
  {:else if view === 'progress'}
    <div class="body">
      {#if incoming && incoming.targets[0]}
        <p role="status">{status.message}</p>
        {@render confirm(incoming, incoming.targets[0])}
      {:else}
        <div>
          <h3>{status.repo}</h3>
          {#if status.where}<p class="muted">{status.where}</p>{/if}
        </div>
        <p role="status">{disconnected ? 'Rushes lost the connection. It will check again in a moment.' : status.message}</p>
        {#if status.state === 'signin'}
          {#key status.id}
            <HubSignIn {status} {sending} send={update} />
          {/key}
        {:else if status.state === 'terms' && status.repo}
          <div class="actions">
            <a class="btn" href={'https://huggingface.co/' + status.repo} target="_blank" rel="noopener noreferrer">Review terms on Hugging Face<Icon name="external" size={13} /></a>
            <button class="btn primary" disabled={sending} onclick={check}>Check again</button>
          </div>
          <p class="muted">Rushes checks when you return and continues the download once you have access.</p>
        {:else if status.state === 'device' && status.user_code && status.verification_uri === 'https://huggingface.co/oauth/device'}
          <div class="actions">
            <strong class="mono code">{status.user_code}</strong>
            <a class="btn primary" href={status.verification_uri} target="_blank" rel="noopener noreferrer">Confirm on Hugging Face<Icon name="external" size={13} /></a>
          </div>
          <p class="muted">Only enter this code on Hugging Face if you asked to sign in on {status.where || 'this computer'}.</p>
        {/if}
        {#if transfer || status.state === 'testing'}
          <ThinBar label="Hugging Face download" done={status.done} total={transfer ? status.size : 0} paused={status.state === 'paused'}
            text={transfer && status.size ? amount(status.done ?? 0) + ' of ' + amount(status.size) : ''} />
        {/if}
        {#if status.state === 'passed'}
          <p class="muted">Your saved choice is unchanged. Choose “Use this model” to use it for edits.</p>
        {/if}
        <div class="actions">
          {#if active}
            {#if transfer}
              <button class="btn" disabled={sending} onclick={() => control(status.state === 'paused' ? 'resume' : 'pause')}>{status.state === 'paused' ? 'Resume' : 'Pause'}</button>
            {/if}
            <button class="btn" disabled={sending} onclick={() => control('cancel')}>Cancel download</button>
          {:else}
            {#if status.job && (status.state === 'failed' || status.state === 'cancelled')}
              <button class="btn" onclick={() => browse(status.job!)}>Find another model</button>
            {/if}
            {#if status.state === 'failed'}<button class="btn" disabled={sending} onclick={() => control('retry')}>Retry</button>{/if}
            <button class="btn primary" onclick={() => dialog.close()}>Done</button>
          {/if}
        </div>
      {/if}
    </div>
  {/if}
</dialog>

<style>
  dialog { width: min(630px, calc(100vw - 2 * var(--s-5))); max-height: calc(100dvh - 2 * var(--s-6)); color: var(--c-text);
    border: 0; padding: var(--s-8); margin: auto; overflow: hidden; overflow-wrap: anywhere; }
  dialog[open] { display: flex; flex-direction: column; gap: var(--s-4); }
  dialog::backdrop { background: var(--c-smoke); }
  h2 { display: flex; align-items: center; gap: var(--s-3); }
  h2:focus { outline: none; }
  header p { margin-top: var(--s-1); }
  .input { flex: 1; min-width: 0; background: var(--c-bg); border-color: var(--c-line); }
  .matches, .body { display: grid; min-height: 0; gap: var(--s-5); padding: var(--s-1); overflow-y: auto; }
  .matches { grid-template-columns: minmax(0, 1fr); }
  .summary, .split, form, .actions, .meta, .agree { display: flex; align-items: center; gap: var(--s-4); }
  .split, .summary { justify-content: space-between; }
  .summary, article { background: var(--c-surface); padding: var(--s-5); border-radius: var(--r-md); }
  .summary { margin: var(--s-4) 0; background: var(--c-raised); }
  .actions, .meta, .destination { flex-wrap: wrap; }
  .actions { justify-content: flex-end; }
  .code { user-select: text; font-size: var(--fs-xl); margin-right: auto; }
  .info, .files, .computer { display: grid; gap: var(--s-2); }
  .meta { gap: var(--s-2) var(--s-5); }
  .meta a, .meta span { display: inline-flex; align-items: center; gap: var(--s-2); }
  .meta a { text-underline-offset: 2px; }
  summary, .files, .computer { font-size: var(--fs-sm); line-height: var(--lh-sm); }
  summary { cursor: pointer; color: var(--c-muted); }
  .files { margin-top: var(--s-3); user-select: text; gap: var(--s-3); }
  .destination { border-top: 1px solid var(--c-line); padding-top: var(--s-4); }
  article .destination { margin-top: var(--s-4); }
  .computer { flex: 1 1 245px; gap: var(--s-1); }
  .computer strong { font-size: var(--fs-md); }
  .more { justify-self: start; }
  .warning, [role='alert'] { color: var(--c-install-warning); }
  .num { white-space: nowrap; }
  .btn { white-space: normal; height: auto; min-height: var(--h-md); max-width: 100%; }
  @media (max-width: 550px) {
    dialog { padding: var(--s-5); }
    h2.t-xl { font-size: var(--fs-lg); line-height: var(--lh-lg); }
    article { padding: var(--s-4); }
    .actions, .summary, form { gap: var(--s-3); flex-wrap: wrap; }
    .input { flex-basis: 200px; }
  }
</style>
