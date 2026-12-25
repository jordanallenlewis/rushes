<!--
  The rules of a style: everything your own profile says, one sentence each, the newest first. Each can be switched off
  (it keeps its value), changed, locked, taken out and undone on its own. The page writes; this says which rule and what.
-->
<script lang="ts">
  import { when } from '../lib/styleWords';
  import type { RulesBody, StyleRule } from '../lib/types';
  import Icon from './Icon.svelte';
  import SettingControl from './SettingControl.svelte';

  let { rules, onchange }: { rules: StyleRule[]; onchange: (body: RulesBody, said: string) => void } = $props();
  const FIRST = 12;
  let all = $state(false);
  let opened = $state('');
  const shown = $derived(all ? rules : rules.slice(0, FIRST));
  const about = (r: StyleRule) => [`${r.from.charAt(0).toUpperCase()}${r.from.slice(1)}`, when(r.at), !r.on && r.else ? `now: ${r.else}` : ''].filter(Boolean).join(' · ');
</script>

<ul class="rules">
  {#each shown as r (r.key)}
    <li data-rule={r.key} class:off={!r.on}>
      <button class="switch" role="switch" aria-checked={r.on} aria-label={r.says} title={r.on ? 'Switch this rule off' : 'Switch it on again'}
        onclick={() => onchange(r.on ? { off: [r.key] } : { on: [r.key] }, `${r.on ? 'Switched off' : 'Switched on'}: ${r.says}.`)}></button>
      <div class="what"><p>{r.says}{#if !r.on}<span class="state">Off</span>{/if}{#if r.state === 'locked'}<span class="state"><Icon name="lock" size={12} />Locked</span>{/if}</p><small>{about(r)}</small></div>
      <div class="acts">
        {#if r.undo}<button class="btn sm ghost" title="Back to: {r.undo}" aria-label="Undo the last change of: {r.says}. {r.undo}" onclick={() => onchange({ undo: [r.key] }, `Undone. ${r.undo}.`)}><Icon name="undo" size={14} />Undo</button>{/if}
        <button class="btn sm" aria-expanded={opened === r.key} aria-label="Change: {r.says}" onclick={() => (opened = opened === r.key ? '' : r.key)}>Change</button>
      </div>
      {#if opened === r.key}
        <div class="open">
          {#if r.edit}<span class="set"><span>{r.label}</span><SettingControl setting={r} label={r.label} disabled={!r.on} onset={(value) => onchange({ set: { [r.key]: value } }, `${r.label}: changed.`)} /></span>
          {:else}<p class="note">This one is changed in the profile’s file.</p>{/if}
          <span class="acts">
            <button class="btn sm ghost" aria-pressed={r.state === 'locked'} onclick={() => onchange(r.state === 'locked' ? { unlock: [r.key] } : { lock: [r.key] }, r.state === 'locked' ? `${r.label} is unlocked.` : `${r.label} is locked. No suggestion changes it.`)}><Icon name="lock" size={14} />{r.state === 'locked' ? 'Unlock' : 'Lock'}</button>
            <button class="btn sm ghost" onclick={() => { opened = ''; onchange({ remove: [r.key] }, `Taken out: ${r.says}.`); }}>Take out</button>
          </span>
          <small class="mono">{r.key}</small>
        </div>
      {/if}
    </li>
  {/each}
</ul>
{#if rules.length > FIRST}<button class="btn sm ghost more" aria-expanded={all} onclick={() => (all = !all)}>{all ? 'Show fewer' : `Show all ${rules.length}`}</button>{/if}

<style>
  .rules { list-style: none; margin: 0; padding: 0; }
  li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: var(--s-2) var(--s-5); padding: var(--s-4) 0; border-bottom: 1px solid var(--c-line); }
  .what { min-width: 0; overflow-wrap: anywhere; }
  .what p { text-wrap: pretty; }
  .off .what p { color: var(--c-muted); }
  .state { display: inline-flex; align-items: center; gap: var(--s-1); margin-left: var(--s-3); color: var(--c-muted); font-size: var(--fs-sm); }
  small, .note { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  .acts { display: flex; flex-wrap: wrap; gap: var(--s-2); }
  .open { grid-column: 2 / -1; display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3) var(--s-5); padding: var(--s-3) 0; }
  .set { display: inline-flex; flex-wrap: wrap; align-items: center; gap: var(--s-2) var(--s-4); }
  .set > span:first-child { color: var(--c-muted); }
  .more { align-self: flex-start; }
  @media (max-width: 719px) { li > .acts { grid-column: 2 / -1; } }
  @media (pointer: coarse) { .acts .btn, .more { min-height: var(--h-touch); } }
</style>
