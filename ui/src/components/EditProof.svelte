<script lang="ts">
  // What did each job of this edit: the tool with its version, and for the AI jobs the editing skills with theirs.
  // Opens by itself when something can be done about a second choice.
  import { quiet, type SkillJob, type ToolJob } from '../lib/proof';
  import Icon from './Icon.svelte';
  import InstallTools from './InstallTools.svelte';

  let { tools, skills }: { tools: ToolJob[]; skills: SkillJob[] } = $props();
  const second = $derived(tools.filter((t) => !quiet(t)).length);
  const look = $derived(tools.some((t) => t.needs)); // a tool this computer cannot run is listed, and no warning
  const every = $derived(tools.length === 1 ? 'the 1 job' : `all ${tools.length} jobs`);
  const line = $derived(second ? `${second} of ${tools.length} jobs without the best tool` : tools.some((t) => t.tone === 'chosen') ? `Best or chosen tool for ${every}` : `Best tool for ${every}`);
</script>

{#if tools.length}
  <details class="proof" class:second={look} open={look} data-testid="edit-tools">
    <summary><Icon name={look ? 'warn' : 'check'} size={14} /><span>{line}</span></summary>
    <ul>
      {#each tools as t (t.job)}
        <li><b>{t.job}</b><span>{t.tool}</span>{#if t.version}<small class="mono">{t.version}</small>{/if}{#if t.why}<small>{t.why}</small>{/if}{#if t.fix && !t.missing}<small>{t.fix}</small>{/if}</li>
      {/each}
    </ul>
    {#if tools.some((t) => t.missing)}<div class="act"><InstallTools /></div>{/if}
  </details>
{/if}
{#if skills.length}
  <details class="proof" class:second={skills.some((k) => k.stopped)} open={skills.some((k) => k.stopped)} data-testid="edit-skills">
    <summary><Icon name={skills.some((k) => k.stopped) ? 'warn' : 'check'} size={14} /><span>Editing skills by job</span></summary>
    <ul>
      {#each skills as k (k.job)}
        <li>
          <b>{k.job}</b>{#if k.by}<span>{k.by}</span>{/if}
          {#if k.stopped}<small>Not done by a model: its memory is too small for the editing skills. The rules decided.</small>
          {:else if k.rules}<small>No answer of a model could be used. The rules decided.</small>
          {:else}<small>{k.skills.length === 1 ? '1 skill' : `${k.skills.length} skills`}, {k.form}</small>
            {#each k.skills as skill (skill.name)}<small>{skill.name} <span class="mono">{skill.version}</span></small>{/each}{/if}
        </li>
      {/each}
    </ul>
  </details>
{/if}

<style>
  .proof { flex: none; max-height: 40%; overflow: auto; border-top: 1px solid var(--c-line); font-size: var(--fs-sm); }
  summary { display: flex; align-items: center; gap: var(--s-3); min-height: var(--h-md); padding: 0 var(--s-6); color: var(--c-muted); list-style: none; }
  summary::-webkit-details-marker { display: none; }
  summary:focus-visible { outline-offset: -2px; }
  summary :global(svg) { flex: none; color: var(--c-success); }
  .second summary, .second summary :global(svg) { color: var(--c-text); }
  ul { display: grid; gap: var(--s-4); margin: 0; padding: 0 var(--s-6) var(--s-4); list-style: none; }
  li { display: grid; min-width: 0; color: var(--c-muted); overflow-wrap: anywhere; }
  b { color: var(--c-text); font-weight: 550; }
  small { font-size: var(--fs-sm); }
  .act { padding: 0 var(--s-6) var(--s-5); }
  @media (max-width: 1099px) { .proof { max-height: none; } }
  @media (max-width: 600px) { summary { min-height: var(--h-touch); } }
</style>
