<!-- The quiet things of a style, behind one button: its earlier versions, and a file to share it. -->
<script lang="ts">
  import { plainError } from '../lib/plainError';
  import { when } from '../lib/styleWords';
  import type { ProfileExport, ProfileVersion } from '../lib/types';
  import Icon from './Icon.svelte';

  let { profile, versions, nameOf = (k) => k, busy = false, onrestore, onexport }: { profile: string; nameOf?: (key: string) => string; versions: ProfileVersion[]; busy?: boolean; onrestore?: (n: number) => void; onexport?: () => Promise<ProfileExport> } = $props();
  let made = $state<ProfileExport | null>(null);
  let problem = $state('');
  // 20261225T154812Z -> a date `when` reads
  const day = (at: string) => when(at.replace(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/, '$1-$2-$3T$4:$5:$6Z'));
  const clock = (at: string) => at.replace(/^\d{8}T(\d\d)(\d\d)\d\dZ$/, '$1:$2');
  // the reasons of rule changes, one word each, as people say them
  const DONE: Record<string, string> = { set: 'changed', off: 'switched off', on: 'switched on', undo: 'undone', remove: 'taken out', lock: 'locked', unlock: 'unlocked' };
  const plain = (key: string) => nameOf(key).replace(/ \([^)]*\)$/, ''); // without the unit of the raw value
  const named = (text: string) => text.replace(/\b[a-z_]+\.[a-z_]+(\.[a-z_]+)*\b/g, plain);
  function why(v: ProfileVersion): string {
    if (!v.reason) return 'No reason given';
    if (!v.reason.startsWith('rules: ')) return `Before: ${named(v.reason.replace(/^rushes profile (\w+) --write/, '$1'))}`;
    return `Before: ${v.reason.slice(7).split('; ').map((x) => { const [did, ...keys] = x.split(' '); return DONE[did] ? `${named(keys.join(' '))} ${DONE[did]}` : named(x); }).join('; ')}`;
  }
  function save(name: string, text: string) {
    const url = URL.createObjectURL(new Blob([text], { type: 'application/octet-stream' }));
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
  async function share() {
    if (!onexport) return;
    problem = ''; made = null;
    try {
      const f = await onexport();
      save(f.file, f.text); save(f.lock_file, f.lock);
      made = f;
    } catch (e) { const { text, fix } = plainError(e); problem = `${text} ${fix}`.trim(); }
  }
</script>

<details class="menu" data-testid="style-menu">
  <summary class="btn sm ghost"><Icon name="clock" size={14} />History and export</summary>
  <div class="body">
    {#if onexport}
      <section><h3>Export</h3><p class="note">Saves this style as two files that belong together. Your style notes, your paths and your brand files stay here.</p>
        <button class="btn sm" disabled={busy} onclick={share}><Icon name="download" size={14} />Export {profile}</button>
        {#if made}<p class="note" role="status">Saved {made.file} and {made.lock_file}.{#if made.left_out.length}{' '}Not in the file: {made.left_out.map((x) => x.label).join(', ')}.{/if}</p>{/if}
        {#if problem}<p class="bad" role="alert">{problem}</p>{/if}</section>
    {/if}
    <section><h3>History</h3>
      {#if !versions.length}<p class="note">No change yet. Every change keeps the version before it.</p>{/if}
      <ol>{#each [...versions].reverse() as v (v.n)}<li><span>{day(v.at)}, {clock(v.at)}<small>{why(v)}</small></span>{#if onrestore}<button class="btn sm" disabled={busy} aria-label="Go back to version {v.n}" onclick={() => onrestore(v.n)}>Go back to this</button>{/if}</li>{/each}</ol>
    </section>
  </div>
</details>

<style>
  .menu { min-width: 0; }
  summary { display: inline-flex; align-items: center; gap: var(--s-2); list-style: none; cursor: pointer; }
  summary::-webkit-details-marker { display: none; }
  .body { display: flex; flex-direction: column; gap: var(--s-6); margin-top: var(--s-3); padding: var(--s-5); border: 1px solid var(--c-line); border-radius: var(--r-md); background: var(--c-surface); }
  section { display: flex; flex-direction: column; align-items: flex-start; gap: var(--s-3); }
  h3 { font-size: var(--fs-sm); line-height: var(--lh-sm); }
  ol { width: 100%; max-height: 280px; margin: 0; padding: 0; overflow: auto; list-style: none; }
  li { display: flex; align-items: center; justify-content: space-between; gap: var(--s-4); padding: var(--s-3) 0; border-bottom: 1px solid var(--c-line); }
  li span { min-width: 0; overflow-wrap: anywhere; }
  small { display: block; }
  small, .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .bad { color: var(--c-danger); font-size: var(--fs-sm); }
  @media (pointer: coarse) { .btn { min-height: var(--h-touch); } }
</style>
