<script lang="ts">
  // The way without a speech model: what was said, written down with its times. For a project with one recording.
  import { app } from '../../lib/app.svelte';
  let { take, onused, again = false }: { take: string; onused: () => void; again?: boolean } = $props();
  let picker = $state<HTMLInputElement | null>(null);
  async function use(file: File | undefined) {
    if (!file) return;
    const ending = /\.(srt|vtt)$/i.exec(file.name)?.[1].toLowerCase();
    if (!ending) { app.toast('error', `${file.name} is not a transcript with times`, 'Choose an .srt or .vtt file.'); return; }
    try { await app.client.uploadWhole(take, new File([file], `transcript.${ending}`), () => undefined); onused(); } catch (e) { app.error(e, 'The transcript could not be used'); }
  }
</script>

<button class="btn sm ghost" onclick={() => picker?.click()}>{again ? 'Choose another' : 'Use my own transcript (.srt or .vtt)'}</button>
<input bind:this={picker} hidden type="file" accept=".srt,.vtt" aria-label="Transcript file" onchange={(e) => { const f = e.currentTarget.files?.[0]; e.currentTarget.value = ''; void use(f); }} />
