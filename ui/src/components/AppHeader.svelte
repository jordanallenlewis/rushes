<script lang="ts">
  import { app } from '../lib/app.svelte';
  import { DOCS_URL } from '../lib/home';
  import Icon from './Icon.svelte';
  import Logo from './Logo.svelte';
  import MobileSheet from './MobileSheet.svelte';
  let { current = 'projects' }: { current?: 'projects' | 'new' | 'setup' | 'settings' } = $props();
  let menu = $state(false);
  const settings = $derived(app.caps.setup ? { href: '#/settings', label: 'Settings' } : app.caps.ai_services ? { href: '#/ai', label: 'AI services' } : null);
</script>

<header class="app-header">
  <a href="#/" class="brand" aria-label="Rushes, all projects"><Logo /><span>Rushes</span></a>
  <nav aria-label="Main">
    <a class="nav-link" class:current={current === 'projects'} href="#/">Projects</a>
    {#if app.caps.new_take}<a class="nav-link" class:current={current === 'new'} href="#/new">New project</a>{/if}
    {#if settings}<a class="nav-link" class:current={current === 'settings'} aria-current={current === 'settings' ? 'page' : undefined} href={settings.href}>{settings.label}</a>{/if}
  </nav>
  <span class="sp"></span>
  <a class="btn ghost docs" href={DOCS_URL} target="_blank" rel="noopener noreferrer"><Icon name="note" />Docs</a>
  <button class="btn icon ghost shortcuts" data-command="help.shortcuts" onclick={() => (app.sheet = true)} aria-label="Keyboard shortcuts"><Icon name="keyboard" /></button>
  <button class="btn icon ghost mobile-menu" onclick={() => (menu = true)} aria-label="Open navigation"><Icon name="more" /></button>
</header>

<MobileSheet bind:open={menu} title="Navigation">
  <nav class="sheet-nav" aria-label="Mobile">
    <a class="btn" href="#/" onclick={() => (menu = false)}>Projects</a>
    {#if app.caps.new_take}<a class="btn" href="#/new" onclick={() => (menu = false)}>New project</a>{/if}
    {#if settings}<a class="btn" href={settings.href} onclick={() => (menu = false)}>{settings.label}</a>{/if}
    <a class="btn" href={DOCS_URL} target="_blank" rel="noopener noreferrer">Docs</a>
    <button class="btn" onclick={() => { menu = false; app.sheet = true; }}>Keyboard shortcuts</button>
  </nav>
</MobileSheet>

<style>
  .app-header { min-height: 68px; display: flex; align-items: center; gap: var(--s-6); padding: var(--s-6) var(--s-9); border-bottom: 1px solid var(--c-line); }
  .brand { display: inline-flex; align-items: center; gap: var(--s-4); color: var(--c-text); text-decoration: none; font-weight: 650; font-size: var(--fs-lg); }
  nav { display: flex; align-items: center; gap: var(--s-4); }
  .nav-link { min-height: 36px; display: inline-flex; align-items: center; padding: 0 var(--s-4); border-radius: var(--r-sm); color: var(--c-muted); text-decoration: none; }
  .nav-link:hover, .nav-link.current { color: var(--c-text); background: var(--c-raised); }
  .sp { flex: 1; }
  .mobile-menu { display: none; }
  .sheet-nav { display: grid; gap: var(--s-4); }
  @media (max-width: 600px) {
    .app-header { min-height: 60px; padding: max(var(--s-4), env(safe-area-inset-top)) max(var(--s-6), env(safe-area-inset-right)) var(--s-4) max(var(--s-6), env(safe-area-inset-left)); }
    .brand span, .app-header > nav, .docs, .shortcuts { display: none; }
    .mobile-menu { display: inline-flex; }
  }
  @media (pointer: coarse) { .nav-link { min-height: 44px; } }
</style>
