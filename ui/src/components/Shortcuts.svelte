<script lang="ts">
  // Every shortcut of the app, read from the command registry, with a search and a way to change each one. A change is
  // kept for this browser or app window and applies at once.
  import { tick } from 'svelte';
  import { bindable, commands, fuzzy, showKeys, type ShortcutRow } from '../lib/commands.svelte';

  let query = $state('');
  /** The command whose new keys are being asked for. */
  let recording = $state<string | null>(null);
  /** A key that another command has: asked before it is taken away. */
  let clash = $state<{ id: string; key: string; other: ShortcutRow } | null>(null);
  let said = $state('');
  let root = $state<HTMLDivElement>();

  const groups = $derived.by(() => {
    const q = query.trim();
    const m = new Map<string, ShortcutRow[]>();
    for (const r of commands.shortcuts) {
      if (q && fuzzy(q, r.title) === null && fuzzy(q, r.group) === null && !showKeys(r.keys).some((k) => k.toLowerCase().includes(q.toLowerCase()))) continue;
      m.set(r.group, [...(m.get(r.group) ?? []), r]);
    }
    return [...m.entries()];
  });

  const focusNow = (el: HTMLElement) => { el.focus(); };
  const button = (id: string) => root?.querySelector<HTMLElement>(`[data-shortcut="${id}"] .change`);
  function start(id: string) { clash = null; recording = id; said = ''; }
  async function stop(id: string) { recording = null; clash = null; await tick(); button(id)?.focus(); }
  function record(e: KeyboardEvent, r: ShortcutRow) {
    if (e.key === 'Tab') { recording = null; return; }
    e.preventDefault(); e.stopPropagation(); // a key pressed here is the answer, never a shortcut
    if (e.key === 'Escape') return void stop(r.id);
    const key = bindable(e);
    if (!key) return;
    const other = commands.taken(r.id, key);
    if (other) { clash = { id: r.id, key, other }; recording = null; return; }
    commands.rebind(r.id, key);
    said = `${r.title}: ${showKeys(key)[0]}`;
    void stop(r.id);
  }
  function replace() {
    if (!clash) return;
    const { id, key, other } = clash;
    commands.unbind(other.id, key);
    commands.rebind(id, key);
    said = `“${other.title}” no longer uses ${showKeys(key)[0]}.`;
    void stop(id);
  }
  function reset(r: ShortcutRow) { commands.rebind(r.id, null); said = `${r.title}: back to ${showKeys(r.defaultKeys).join(' or ')}`; }
  /** Some names stand in several groups (Redo): the group is said with them. */
  const told = (title: string, group: string) => (groups.filter(([, all]) => all.some((x) => x.title === title)).length > 1 ? `${title}, ${group}` : title);
</script>

<div class="shortcuts" bind:this={root}>
  <div class="find">
    <input class="input" type="search" placeholder="Search shortcuts" aria-label="Search shortcuts" autocomplete="off" spellcheck="false" bind:value={query} />
    <button class="btn ghost" disabled={!commands.rebound} onclick={() => { commands.resetKeys(); said = 'Every shortcut is back to its own keys.'; }}>Reset all</button>
  </div>
  <p class="sr-only" role="status" aria-live="polite">{said}</p>
  {#each groups as [group, list] (group)}
    <section aria-label={group}>
      <h3 class="label">{group}</h3>
      <ul>
        {#each list as r (r.id)}
          <li class="srow" data-shortcut={r.id} class:changed={r.changed}>
            <span class="title">{r.title}</span>
            {#if recording === r.id}
              <button class="btn sm rec" {@attach focusNow} aria-label="Press the new keys for {r.title}. Escape cancels." onkeydown={(e) => record(e, r)} onblur={() => { if (recording === r.id) recording = null; }}>Press the keys…</button>
            {:else if clash?.id === r.id}
              <span class="clash" role="alert"><kbd class="kbd">{showKeys(clash.key)[0]}</kbd> is “{clash.other.title}”.</span>
              <button class="btn sm" {@attach focusNow} onclick={replace}>Use it here</button>
              <button class="btn sm ghost" onclick={() => stop(r.id)}>Cancel</button>
            {:else}
              <span class="keys">{#each showKeys(r.keys) as k, i (k)}{#if i}<span class="or">or</span>{/if}<kbd class="kbd">{k}</kbd>{:else}<span class="or">None</span>{/each}</span>
              {#if r.changed}<button class="btn sm ghost undo" aria-label="Reset the shortcut of {told(r.title, group)}" title="Back to {showKeys(r.defaultKeys).join(' or ')}" onclick={() => reset(r)}>Reset</button>{/if}
              {#if r.fixed}<span class="fixed" title="Its keys say which way it goes, so they stay.">Fixed</span>{:else}<button class="btn sm ghost change" aria-label="Change the shortcut of {told(r.title, group)}" onclick={() => start(r.id)}>Change</button>{/if}
            {/if}
          </li>
        {/each}
      </ul>
    </section>
  {:else}
    <p class="none">No shortcut matches “{query}”.</p>
  {/each}
</div>

<style>
  .find { display: flex; align-items: center; gap: var(--s-4); margin-bottom: var(--s-5); }
  .find .input { flex: 1; min-width: 0; }
  section + section { margin-top: var(--s-7); }
  h3 { margin-bottom: var(--s-2); }
  ul { list-style: none; margin: 0; padding: 0; }
  .srow { display: flex; align-items: center; gap: var(--s-4); min-height: var(--h-touch); }
  .srow + .srow { border-top: 1px solid var(--c-line); }
  .title { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .keys { display: inline-flex; flex: none; align-items: center; gap: var(--s-2); }
  .or, .none { color: var(--c-faint); font-size: var(--fs-sm); }
  .changed .kbd { color: var(--c-text); }
  .change, .undo { flex: none; color: var(--c-muted); }
  .fixed { flex: none; min-width: 56px; padding: 0 var(--s-4); color: var(--c-faint); font-size: var(--fs-sm); text-align: center; }
  .rec { flex: none; border-color: var(--c-accent); }
  .clash { flex: none; color: var(--c-warning); font-size: var(--fs-sm); }
  .none { padding: var(--s-6) 0; }
  @media (max-width: 37.5em) { .srow { flex-wrap: wrap; padding: var(--s-3) 0; } .title { flex-basis: 100%; } }
</style>
