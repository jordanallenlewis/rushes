<script lang="ts">
  // The command palette (Cmd/Ctrl+K): every command that can run now, filtered as you type. A first character picks
  // a mode: ">" commands (the default), "#" a project, "@" a decision of the open review, "?" help.
  import { onMount } from 'svelte';
  import { commands, fuzzy, PREFIXES, search, showKeys, type Prefix } from '../lib/commands.svelte';
  import { popIn, popOut } from '../lib/motion';
  import Icon from './Icon.svelte';

  interface Row { id: string; title: string; alias?: string; detail?: string; icon?: string; keys?: string; seed?: string; run: () => void }

  let query = $state(commands.seed);
  let at = $state(0);
  let input = $state<HTMLInputElement>();
  let list = $state<HTMLUListElement>();

  const prefix = $derived<Prefix>((PREFIXES as readonly string[]).includes(query[0]) ? (query[0] as Prefix) : '>');
  const text = $derived(query[0] === prefix ? query.slice(1).trimStart() : query);
  const provider = $derived(prefix === '>' ? null : commands.provider(prefix));
  $effect(() => provider?.load?.());
  const rows = $derived.by<Row[]>(() => {
    if (prefix === '>') return search(commands.all, text).map(({ command: c, alias }) => ({ id: c.id, title: c.title, alias, icon: c.icon, keys: c.keys, run: () => c.run() }));
    if (!provider) return [];
    return provider.items()
      .map((item, i) => ({ item, score: fuzzy(text, `${item.title} ${item.detail ?? ''}`), i }))
      .filter((x) => x.score !== null)
      .sort((a, b) => (text ? b.score! - a.score! : 0) || a.i - b.i)
      .map((x) => x.item);
  });
  const placeholder = $derived(prefix === '>' ? 'Type a command, or # project, @ decision, ? help' : (provider?.placeholder ?? 'Nothing to list here'));
  const cur = $derived(Math.min(at, Math.max(0, rows.length - 1)));

  onMount(() => input?.focus());
  $effect(() => {
    void cur;
    list?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  });

  function choose(row: Row | undefined) {
    if (!row) return;
    if (row.seed !== undefined) {
      query = row.seed;
      at = 0;
      input?.focus();
      return;
    }
    commands.close(); // the focus goes back first: the command may then move it (a dialog, another view)
    row.run();
  }
  function key(e: KeyboardEvent) {
    const n = rows.length;
    const move = (to: number) => { e.preventDefault(); at = n ? (to + n) % n : 0; };
    if (e.key === 'ArrowDown') move(cur + 1);
    else if (e.key === 'ArrowUp') move(cur - 1);
    else if (e.key === 'PageDown') { e.preventDefault(); at = Math.min(n - 1, cur + 7); }
    else if (e.key === 'PageUp') { e.preventDefault(); at = Math.max(0, cur - 7); }
    else if (e.key === 'Home' && !query) move(0);
    else if (e.key === 'End' && !query) move(n - 1);
    else if (e.key === 'Enter') { e.preventDefault(); choose(rows[cur]); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); commands.close(); }
    else if (e.key === 'Tab') e.preventDefault(); // the palette is one field: focus stays in it
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="catch" onpointerdown={() => commands.close()}></div>
<div class="palette" role="dialog" aria-modal="true" aria-label="Command palette" in:popIn out:popOut>
  <div class="field">
    <Icon name="search" />
    <input
      bind:this={input}
      bind:value={query}
      oninput={() => (at = 0)}
      onkeydown={key}
      {placeholder}
      role="combobox"
      aria-label="Command"
      aria-expanded={rows.length > 0}
      aria-controls={rows.length ? 'palette-list' : undefined}
      aria-activedescendant={rows[cur] ? `palette-${cur}` : undefined}
      aria-autocomplete="list"
      autocomplete="off"
      autocapitalize="off"
      spellcheck="false"
    />
  </div>
  {#if rows.length}
    <ul bind:this={list} id="palette-list" role="listbox" aria-label="Results">
      {#each rows as row, i (row.id)}
        <!-- svelte-ignore a11y_click_events_have_key_events -->
        <li id="palette-{i}" role="option" aria-selected={i === cur} data-command={prefix === '>' ? row.id : undefined} onpointermove={() => (at = i)} onclick={() => choose(row)}>
          <Icon name={row.icon ?? (prefix === '#' ? 'folder' : prefix === '@' ? 'dot-lg' : prefix === '?' ? 'question' : 'command')} />
          <span class="title">{row.title}{#if row.alias}{' '}<span class="alias">({row.alias})</span>{/if}{#if row.detail}{' '}<span class="alias">{row.detail}</span>{/if}</span>
          {#if row.keys}<span class="keys">{#each showKeys(row.keys) as k (k)}<kbd class="kbd">{k}</kbd>{/each}</span>{/if}
        </li>
      {/each}
    </ul>
  {:else}
    <p class="none" role="status">{prefix !== '>' && !provider ? 'Nothing to list here.' : text ? `Nothing matches “${text}”.` : 'Nothing here yet.'}</p>
  {/if}
  <p class="foot" aria-hidden="true"><span><kbd class="kbd">↑</kbd><kbd class="kbd">↓</kbd> move</span><span><kbd class="kbd">↵</kbd> run</span><span><kbd class="kbd">Esc</kbd> close</span><span class="modes"><kbd class="kbd">#</kbd> projects <kbd class="kbd">@</kbd> decisions <kbd class="kbd">?</kbd> help</span></p>
</div>

<style>
  .catch { position: fixed; inset: 0; z-index: 90; }
  .palette { position: fixed; z-index: 91; top: 18vh; left: 50%; width: min(40rem, calc(100vw - var(--s-6))); margin-left: calc(min(40rem, calc(100vw - var(--s-6))) / -2); display: flex; flex-direction: column; overflow: hidden; border-radius: var(--r-md); background: var(--c-raised); box-shadow: var(--e-pop); }
  .field { display: flex; align-items: center; gap: var(--s-4); height: var(--h-touch); padding: 0 var(--s-5); border-bottom: 1px solid var(--c-line); color: var(--c-faint); }
  input { flex: 1; min-width: 0; height: 100%; padding: 0; border: 0; background: transparent; color: var(--c-text); font-size: var(--fs-lg); font-weight: var(--fw-md); outline: none; }
  input::placeholder { color: var(--c-faint); }
  /* seven rows and half of the eighth: the cut row says there is more */
  ul { list-style: none; margin: 0; padding: var(--s-2); max-height: calc(2.25rem * 7.5 + var(--s-2)); overflow-y: auto; }
  li { position: relative; display: flex; align-items: center; gap: var(--s-4); height: 2.25rem; padding: 0 var(--s-4); border-radius: var(--r-sm); color: var(--c-muted); }
  :global(html[data-text='large']) li { height: auto; min-height: 2.25rem; }
  li[aria-selected='true'] { background: var(--c-hover); color: var(--c-text); }
  li[aria-selected='true']::before { content: ''; position: absolute; left: 0; top: var(--s-3); bottom: var(--s-3); width: 2px; background: var(--c-text); }
  .title { flex: 1; min-width: 0; overflow: hidden; color: var(--c-text); text-overflow: ellipsis; white-space: var(--one-line); }
  .alias { color: var(--c-faint); }
  .keys { display: inline-flex; flex: none; gap: var(--s-2); }
  .none { padding: var(--s-6) var(--s-5); color: var(--c-muted); }
  .foot { display: flex; align-items: center; gap: var(--s-6); height: var(--h-sm); padding: 0 var(--s-5); border-top: 1px solid var(--c-line); color: var(--c-faint); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .foot span { display: inline-flex; align-items: center; gap: var(--s-2); white-space: nowrap; }
  .modes { margin-left: auto; }
  @media (max-width: 37.5em) { .palette { top: var(--s-4); } .foot .modes { display: none; } }
  :global(html[data-text='large']) .foot { height: auto; flex-wrap: wrap; }
</style>
