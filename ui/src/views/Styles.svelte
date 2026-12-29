<script lang="ts">
  // Shared styles (#826, #827): finding one, looking at one, sharing one of yours. Reached from Profiles and from the
  // styles of a new project; the sidebar has no entry for it.
  import { app } from '../lib/app.svelte';
  import { hub } from '../lib/hub.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Toolbar from '../components/Toolbar.svelte';
  import { brokenLink } from '../lib/styleWords';
  import BadLink from './styles/BadLink.svelte';
  import BrowseStyles from './styles/BrowseStyles.svelte';
  import Published from './styles/Published.svelte';
  import ShareStyle from './styles/ShareStyle.svelte';
  import StylePage from './styles/StylePage.svelte';
  const at = $derived(app.route.section ?? '');
  const bad = $derived(!!at && at !== 'saved' && at !== 'published' && !at.startsWith('share:') && !!brokenLink(at));
  $effect(() => { if (app.caps.hub) void hub.load().then(() => { if (!at && hub.state?.enabled && Object.keys(hub.state.profiles).length && !hub.checked) return hub.check(); }).catch(() => undefined); });
</script>

{#if app.capsLoaded && !app.caps.hub}
  <Toolbar crumbs={[{ label: 'Taste Library', href: '#/profiles' }, { label: 'Shared tastes' }]} />
  <EmptyState icon="profile" title="Shared tastes are not open yet"><p>Until then you can send a taste as a file: export it from one Rushes and import it in another.</p><a class="btn" href="#/profiles">Go to your tastes</a></EmptyState>
{:else if app.capsLoaded}
  {#if at.startsWith('share:')}{#key at}<ShareStyle profile={at.slice(6)} />{/key}
  {:else if at === 'published'}<Published />
  {:else if bad}<BadLink {at} />
  {:else if at.includes('/')}{#key at}<StylePage id={at} />{/key}
  {:else}{#key `${at} ${hub.elsewhere}`}<BrowseStyles person={at.startsWith('@') ? at.slice(1) : ''} saved={at === 'saved' && !hub.elsewhere} />{/key}{/if}
{/if}
