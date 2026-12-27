import { app } from './app.svelte';

// Older servers cannot identify the library. Their drafts can only be reused on this page.
const page = Math.random().toString(36);
const scoped = (key: string) => key + ':' + (app.client.libraryId ?? page);

export function readDraft<T>(key: string): T | null {
  try { return JSON.parse(localStorage.getItem(scoped(key)) ?? 'null'); }
  catch { return null; }
}

export function writeDraft(key: string, value: unknown): void {
  try {
    if (value == null) localStorage.removeItem(scoped(key));
    else localStorage.setItem(scoped(key), JSON.stringify(value));
  } catch { /* storage can be full or disabled */ }
}
