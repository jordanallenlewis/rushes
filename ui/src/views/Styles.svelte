<script lang="ts">
  // Shared styles (#826, #827): finding one, looking at one, sharing one of yours. Reached from Profiles and from the
  // styles of a new project; the sidebar has no entry for it.
  import { app } from '../lib/app.svelte';
  import { hub } from '../lib/hub.svelte';
  import EmptyState from '../components/EmptyState.svelte';
  import Toolbar from '../components/Toolbar.svelte';
  import BrowseStyles from './styles/BrowseStyles.svelte';
  import ShareStyle from './styles/ShareStyle.svelte';
  import StylePage from './styles/StylePage.svelte';
  const at = $derived(app.route.section ?? '');
  $effect(() => { if (app.caps.hub) void hub.load().then(() => { if (!at.startsWith('share:') && hub.state?.enabled && Object.keys(hub.state.profiles).length && !hub.checked) return hub.check(); }).catch(() => undefined); });
</script>

{#if app.capsLoaded && !app.caps.hub}
  <Toolbar crumbs={[{ label: 'Profiles', href: '#/profiles' }, { label: 'Shared styles' }]} />
  <EmptyState icon="profile" title="Not in this version"><p>This Rushes server does not know shared styles. Update Rushes to find some.</p></EmptyState>
{:else if app.capsLoaded}
  {#if at.startsWith('share:')}{#key at}<ShareStyle profile={at.slice(6)} />{/key}
  {:else if at.includes('/')}{#key at}<StylePage id={at} />{/key}
  {:else}{#key at}<BrowseStyles person={at.startsWith('@') ? at.slice(1) : ''} />{/key}{/if}
{/if}
