import english from './locales/en.json';

type Key = keyof typeof english;
type Values = Record<string, string | number>;

// Studio controls are English for now. Speech language belongs to a recording, never the interface.
export function msg(key: Key, values: Values = {}): string {
  return english[key].replace(/\{(\w+)\}/g, (token, name: string) => Object.hasOwn(values, name) ? String(values[name]) : token);
}
