<script lang="ts">
  import { app } from '../../lib/app.svelte';

  // Only coordinates and times are entered. This example stays in the open sheet, separate from every taste.
  let rush = $state('main');
  let from = $state(4);
  let until = $state(6);
  let left = $state(10);
  let top = $state(20);
  let width = $state(30);
  let height = $state(10);
  const valid = $derived([from, until, left, top, width, height].every(Number.isFinite)
    && from >= 0 && until > from && left >= 0 && top >= 0 && width > 0 && height > 0 && left + width <= 100 && top + height <= 100);
  const box = $derived({ rush, t0: from, t1: until, x: left / 100, y: top / 100, w: width / 100, h: height / 100 });
</script>

<details>
  <summary>What privacy checks can miss</summary>
  <p>Rushes checks the transcript for passwords, keys, email addresses, phone numbers and card numbers.
    {#if app.caps.scan_gitleaks}Gitleaks adds extra checks on this computer.{:else}Installing Gitleaks adds more checks for secrets.{/if}
  </p>
  <p>Names, addresses, misheard words, faces and number plates can slip through. Watch the finished video before sharing it.</p>
  <p>In <b>Your taste</b>, open <b>Change</b> and <b>Privacy checks</b> to stop the edit or cut a flagged sentence.
    {#if app.caps.scan_ocr}You can also turn on screen reading there.{:else}Reading the screen needs RapidOCR.{/if}
    Brief or moving text can escape the blur.
  </p>
  <details>
    <summary>Block a phrase for one edit</summary>
    <p>Keep private words out of shared tastes. Run the check on this computer with a local project and built-in writing.</p>
    <code>rushes run VIDEO --set hardware.remote=off --set llm.provider=none --set 'scan.words=["private phrase"]' --to scan</code>
    <p>Replace VIDEO with the project folder. The phrase is a search pattern. The terminal history and the project’s work files can contain it. Keep both private.</p>
  </details>
  <details>
    <summary>Blur an area by hand</summary>
    <p>Use seconds in the original recording. Measure the box from the top left as a percentage of the picture.</p>
    <div class="boxes">
      <label>Recording<select class="input" bind:value={rush}><option value="main">Main</option><option value="cam">Camera</option></select></label>
      <label>Start (s)<input class="input" type="number" step="0.1" min="0" bind:value={from} /></label>
      <label>End (s)<input class="input" type="number" step="0.1" min="0" bind:value={until} /></label>
      <label>Left (%)<input class="input" type="number" min="0" max="99" bind:value={left} /></label>
      <label>Top (%)<input class="input" type="number" min="0" max="99" bind:value={top} /></label>
      <label>Width (%)<input class="input" type="number" min="1" max="100" bind:value={width} /></label>
      <label>Height (%)<input class="input" type="number" min="1" max="100" bind:value={height} /></label>
    </div>
    {#if valid}
      <p>Add this box to the <b>redact</b> list in the project’s <b>edits.json</b> file.</p>
      <code>{JSON.stringify(box)}</code>
      <p>This example changes no files. The blur stays in one place and leaves the sound alone.</p>
    {:else}
      <p role="status">Choose an end after the start and keep the box inside the picture.</p>
    {/if}
  </details>
</details>

<style>
  details { padding-block: var(--s-4); border-block-start: 1px solid var(--c-line); }
  details details { padding-block-end: 0; margin-block-start: var(--s-4); }
  summary { cursor: pointer; font-weight: 550; }
  p, label { color: var(--c-muted); font-size: var(--fs-sm); line-height: var(--lh-sm); }
  p, code, .boxes { margin-block-start: var(--s-3); }
  b { font-weight: 500; color: var(--c-text); }
  code { display: block; user-select: all; overflow-wrap: anywhere; font-size: var(--fs-sm); }
  .boxes { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(116px, 100%), 1fr)); gap: var(--s-3); }
  label { display: grid; gap: var(--s-2); }
  .input { width: 100%; min-width: 0; }
</style>
