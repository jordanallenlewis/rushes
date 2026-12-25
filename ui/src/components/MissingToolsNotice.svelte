<script lang="ts">
  // Said when an edit starts: which jobs will not have their first-choice tool, and the one step that installs it.
  import type { MissingTools } from '../lib/types';
  import { INSTALL, byInstaller } from '../lib/proof';
  import InstallTools from './InstallTools.svelte';

  let { missing }: { missing: MissingTools } = $props();
  const sure = $derived(missing.jobs.filter((j) => !j.maybe).length);
  const count = $derived(sure || missing.jobs.length);
</script>

<details class="missing" data-testid="missing-tools">
  <summary>{count === 1 ? '1 job' : `${count} jobs`} {sure ? (count === 1 ? 'does' : 'do') : 'may do'} without the best tool in this edit</summary>
  <ul>{#each missing.jobs as j (j.job)}<li><b>{j.job}</b> {j.tool} is not installed.{j.maybe ? ' This edit may need it.' : ''}{#if missing.fix !== INSTALL || !byInstaller(j.fix)}<span class="fix">{j.fix}</span>{/if}</li>{/each}</ul>
  {#if missing.fix === INSTALL}<InstallTools />{/if}
</details>

<style>
  .missing { margin: var(--s-4) 0 0; color: var(--c-muted); font-size: var(--fs-sm); }
  summary { min-height: var(--h-md); display: flex; align-items: center; }
  ul { display: grid; gap: var(--s-2); margin: 0 0 var(--s-4); padding: 0; list-style: none; }
  b { display: inline-block; color: var(--c-text); font-weight: 550; }
  .fix { display: block; }
  b::first-letter { text-transform: uppercase; }
  li { overflow-wrap: anywhere; }
  @media (max-width: 600px) { summary { min-height: var(--h-touch); } }
</style>
