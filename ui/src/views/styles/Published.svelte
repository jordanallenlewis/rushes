<script lang="ts">
  import { untrack } from 'svelte';
  import { styleHref } from '../../lib/app.svelte';
  import { hub } from '../../lib/hub.svelte';
  import { styleName, when } from '../../lib/styleWords';
  import Toolbar from '../../components/Toolbar.svelte';
  import SignIn from '../../components/styles/SignIn.svelte';

  const list = $derived(hub.libraryKind === 'published' ? hub.library : null);
  $effect(() => { document.title = 'Published tastes · Rushes'; });
  const owner = $derived(hub.handle && hub.connection);
  $effect(() => { if (owner) untrack(() => void hub.readLibrary('published')); });
</script>

<Toolbar crumbs={[{ label: 'Taste Library', href: '#/profiles' }, { label: 'Mine', href: '#/profiles/mine:' }, { label: 'Published' }]} />
<main>
  <div class="wrap">
    <header>
      <h1>Published tastes</h1>
      {#if hub.signedIn && hub.handle && hub.state?.enabled}
        <button class="btn" disabled={hub.fetching} onclick={() => hub.readLibrary('published')}>Refresh</button>
      {/if}
    </header>
    {#if hub.elsewhere}<p>{hub.elsewhereWhy}</p>
    {:else if hub.state && !hub.signedIn && hub.state.enabled}<SignIn why="Find tastes you published on another computer." />
    {:else if hub.signedIn && !hub.handle}<p>You have no published tastes.</p>
    {:else if hub.state && !hub.state.enabled && !list}<p>Shared tastes are off.</p>
    {:else if hub.libraryError}<p role="alert">{hub.libraryError}</p>
    {:else if !list}<p role="status">Checking your publications…</p>
    {:else}
      {#if list.offline && list.as_of}<p role="status">Offline. Last checked {when(list.as_of)}.</p>{/if}
      <ul aria-label="Published tastes">
        {#each list.published as item (item.id)}
          <li>
            <div>
              <h2>{styleName(item.name)}</h2>
              <p>Version {item.latest} · {item.status}</p>
            </div>
            {#if item.status === 'public' && item.verified && !list.offline && hub.state?.enabled}
              <a class="btn" href={styleHref(item.id)}>Preview and get taste</a>
            {:else}
              <p>{item.status === 'public' ? 'Rushes cannot verify this version yet.' : 'Only public tastes can be downloaded.'} Local copies stay here.</p>
            {/if}
          </li>
        {:else}<li>No tastes published yet.</li>{/each}
      </ul>
    {/if}
  </div>
</main>

<style>
  main { flex: 1; overflow: auto; padding: var(--s-8); }
  .wrap { max-width: 760px; margin: auto; display: grid; gap: var(--s-6); overflow-wrap: anywhere; }
  header, li { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: var(--s-4); }
  h1 { font-size: var(--fs-2xl); line-height: var(--lh-2xl); font-weight: var(--fw-2xl); }
  ul { list-style: none; margin: 0; padding: 0; }
  li { border-top: 1px solid var(--c-line); padding: var(--s-6) 0; }
  h2 { font-size: var(--fs-lg); line-height: var(--lh-lg); font-weight: var(--fw-lg); }
  p { color: var(--c-muted); }
</style>
