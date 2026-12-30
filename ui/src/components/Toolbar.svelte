<script lang="ts">
  // The toolbar of every screen, 44 px, which is also the window's title bar in a desktop shell that draws none of its
  // own. Three zones: where you are (the sidebar toggle and the breadcrumbs), the views of this place in the centre,
  // and at the end the one main action, a "more" menu and the bell.
  import type { Snippet } from 'svelte';
  import { commands } from '../lib/commands.svelte';
  import { dragRegion } from '../lib/platform';
  import { shell } from '../lib/shell.svelte';
  import Icon from './Icon.svelte';
  import NoticeCentre from './NoticeCentre.svelte';

  export interface Crumb { label: string; href?: string; title?: string; testid?: string }
  let { crumbs, label = 'Where you are', tail, centre, trailing }: { crumbs: Crumb[]; label?: string; tail?: Snippet; centre?: Snippet; trailing?: Snippet } = $props();
  const keys = $derived(commands.shown('view.sidebar', 'Mod+\\'));
</script>

<header class="toolbar" class:project={!!tail} {...dragRegion()}>
  <div class="lead">
    <button class="btn icon ghost side-toggle" data-command="view.sidebar" aria-label="{shell.rail ? 'Show' : 'Hide'} the sidebar" aria-expanded={!shell.rail} title="{shell.rail ? 'Show' : 'Hide'} the sidebar ({keys})" onclick={() => shell.toggleSidebar()}><Icon name="sidebar" /></button>
    <button class="btn icon ghost nav-open" aria-label="Open navigation" onclick={() => (shell.navOpen = true)}><Icon name="sidebar" /></button>
    <nav class="crumb" aria-label={label}>
      {#each crumbs as c, i (i)}
        {#if i}<Icon name="chevron-right" size={12} />{/if}
        {#if c.href && i < crumbs.length - 1}<a class="c" href={c.href} title={c.title}>{c.label}</a>
        {:else}<span class="c" class:here={i === crumbs.length - 1} title={c.title ?? c.label} data-testid={c.testid} aria-current={i === crumbs.length - 1 && !tail ? 'page' : undefined}>{c.label}</span>{/if}
      {/each}
      {#if tail}<Icon name="chevron-right" size={12} />{@render tail()}{/if}
    </nav>
  </div>
  {#if centre}<div class="centre">{@render centre()}</div>{/if}
  <div class="trail">{@render trailing?.()}<NoticeCentre /></div>
</header>

<style>
  /* the trailing zone never gives way (its buttons would run under the tabs): the breadcrumb shortens instead */
  .toolbar { flex: none; display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(max-content, 1fr); align-items: center; gap: var(--s-6); height: var(--w-toolbar); padding: 0 var(--s-5); border-bottom: 1px solid var(--c-line); background: var(--c-surface); }
  .lead { display: flex; align-items: center; gap: var(--s-4); min-width: 0; }
  .crumb { display: flex; align-items: center; gap: var(--s-3); min-width: 0; color: var(--c-faint); }
  .c { flex: 0 1 auto; min-width: 0; overflow: hidden; color: var(--c-muted); text-decoration: none; text-overflow: ellipsis; white-space: nowrap; }
  a.c { flex: none; }
  a.c:hover { color: var(--c-text); }
  .c.here { min-width: 4ch; color: var(--c-text); font-weight: 600; }
  .centre { display: flex; justify-content: center; min-width: 0; }
  .trail { grid-column: 3; display: flex; align-items: center; justify-content: flex-end; gap: var(--s-4); min-width: 0; }
  .nav-open { display: none; }
  /* a 28 px icon button is pressed on 40 x 40: the toolbar is 44 px high and its buttons are 8 px apart */
  @media (pointer: fine) {
    .toolbar :global(.btn.icon), .toolbar :global(.seg > button), .toolbar :global(.seg > a) { position: relative; }
    .toolbar :global(.btn.icon)::before { content: ''; position: absolute; inset: -6px; }
    .toolbar :global(.seg > button)::before, .toolbar :global(.seg > a)::before { content: ''; position: absolute; inset: -8px 0; }
  }
  :global(html[data-inactive]) .toolbar { color: var(--c-faint); }
  /* native window chrome. macOS: the three window buttons reach 68 px from the left, past a 52 px rail and over a
     hidden sidebar. Windows: the page's own caption buttons take 138 px at the end. Mica shows through the toolbar. */
  :global(html[data-titlebar='overlay'][data-os='mac']:not([data-fullscreen]) .sidebar.rail ~ .col) .toolbar { padding-left: 28px; }
  :global(html[data-captions='page']) .toolbar { padding-right: calc(138px + var(--s-4)); }
  :global(html[data-material='mica']) .toolbar { background: transparent; }
  :global(html[data-inactive]) .c, :global(html[data-inactive]) .c.here { color: var(--c-faint); }
  /* Centre the tabs while both sides fit. Reserve the run switcher and a readable slice of the name
     when measuring the first row. If the actions need more space they get their own row. */
  @media (min-width: 1100px) {
    .project { display: flex; flex-wrap: wrap; height: auto; row-gap: 0; }
    .project .lead, .project .trail { flex: 1 0 0; min-width: min-content; min-height: calc(var(--w-toolbar) - 1px); }
    .project .centre { flex: none; }
    .project .crumb { flex: 1; min-width: min-content; }
    .project .c.here { flex: 1 0 auto; width: 8em; max-width: max-content; }
  }
  /* Make room for Review's actions. Projects is also in the sidebar. */
  @media (min-width: 1100px) and (max-width: 1599px) {
    .project:has(:global([data-command='review.apply'])) { column-gap: var(--s-4); }
    .project:has(:global([data-command='review.apply'])) .trail { gap: var(--s-3); }
    .project:has(:global([data-command='review.apply'])) a.c, .project:has(:global([data-command='review.apply'])) a.c + :global(svg) { display: none; }
  }
  @media (pointer: coarse) { .toolbar { height: auto; min-height: var(--w-toolbar); padding-top: var(--s-2); padding-bottom: var(--s-2); } }
  @media (pointer: coarse) { .project:has(:global([data-command='review.apply'])) .trail { gap: var(--s-4); } }
  @media (max-width: 1099px) {
    /* no room for one row: where you are keeps a width that can be read, the buttons go under it when they no longer fit
       beside it, and the views have a row of their own */
    .toolbar { display: flex; flex-wrap: wrap; row-gap: var(--s-2); height: auto; min-height: var(--w-toolbar); }
    .lead { flex: 1 1 400px; }
    .trail { flex: none; max-width: 100%; margin-left: auto; }
    .centre { order: 1; flex: 1 0 100%; padding-bottom: var(--s-4); }
    .centre > :global(*) { width: 100%; }
  }
  @media (max-width: 600px) {
    .toolbar { padding: max(var(--s-2), env(safe-area-inset-top)) max(var(--s-5), env(safe-area-inset-right)) 0 max(var(--s-5), env(safe-area-inset-left)); }
    /* where you are takes two lines at most (the rest of a long name is in the menu, #1018), and larger text sends the
       buttons under it */
    .toolbar { column-gap: var(--s-4); }
    .lead { flex: 1 1 calc(var(--h-touch) + 7em); }
    .c.here { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow-wrap: anywhere; white-space: normal; }
    .side-toggle, .centre, .crumb .c:not(.here), .crumb > :global(svg) { display: none; }
    .nav-open { display: inline-flex; }
    :global(html[data-titlebar='overlay'][data-os='mac']:not([data-fullscreen])) .toolbar { padding-left: 84px; }
  }
  @media (max-width: 320px) {
    .crumb[aria-label="Project"] .c.here { display: block; white-space: nowrap; }
  }
</style>
