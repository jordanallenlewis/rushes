// Private text belongs to this origin only. Never put it in a preference cookie.
export function readDraft<T>(key: string): T | null {
  try { return JSON.parse(localStorage.getItem(key) ?? sessionStorage.getItem(key) ?? 'null'); }
  catch { return null; }
}

export function writeDraft(key: string, value: unknown): void {
  try {
    if (value == null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
    sessionStorage.removeItem(key); // an older tab kept its draft here
  } catch { /* storage can be full or disabled */ }
}
