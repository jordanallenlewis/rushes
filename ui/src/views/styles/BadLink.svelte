<script lang="ts">
  // A link that leads to no style: what is wrong with it, and the way on. Nothing was asked anywhere.
  import { styleHref } from '../../lib/app.svelte';
  import { brokenLink } from '../../lib/styleWords';
  import EmptyState from '../../components/EmptyState.svelte';
  import Toolbar from '../../components/Toolbar.svelte';
  let { at }: { at: string } = $props();
  const wrong = $derived(brokenLink(at));
  $effect(() => { document.title = 'This link leads to no taste · Rushes'; });
</script>

<Toolbar crumbs={[{ label: 'Taste Library', href: '#/profiles' }, { label: 'Browse tastes', href: '#/styles' }, { label: 'Broken link' }]} />
<main class="page" data-testid="broken-link">
  <h1 class="sr-only">Browse tastes</h1>
  <EmptyState level={2} icon="link" title="This link leads to no taste"><p>{wrong?.text}</p>
    <div class="acts">{#if wrong?.maybe}<a class="btn" href={styleHref(wrong.maybe)}>Open {wrong.maybe}</a>{/if}<a class="btn" class:primary={!wrong?.maybe} href={styleHref()}>See all tastes</a></div></EmptyState>
</main>

<style>
  .page { flex: 1; min-height: 0; overflow: auto; padding: var(--s-9) var(--s-6); overflow-wrap: anywhere; }
  .acts { display: flex; justify-content: center; flex-wrap: wrap; gap: var(--s-4); margin-top: var(--s-6); }
  .acts .btn { max-width: 100%; height: auto; min-height: var(--h-md); white-space: normal; }
  @media (pointer: coarse) { .acts .btn { min-height: var(--h-touch); align-content: center; } }
</style>
