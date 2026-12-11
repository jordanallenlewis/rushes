// Plain-words rendering of the agent's decision records. The raw keys and ids stay available for the details
// disclosure; the card itself speaks in sentences a person can act on.

const clock = (secs: number): string => `${Math.floor(secs / 60)}:${String(Math.floor(secs % 60)).padStart(2, '0')}`;

/** "covers the jump cut at 12.40 s" -> "covers the jump cut at 0:12" */
export function plainTimes(text: string): string {
  return text.replace(/(\d+(?:\.\d+)?)\s?s\b/g, (_m, n: string) => (Number(n) >= 1 && /\./.test(n) ? clock(Number(n)) : `${n} s`));
}

type Loose = Record<string, unknown>;
const isObj = (v: unknown): v is Loose => typeof v === 'object' && v !== null && !Array.isArray(v);

/** A short sentence for a chosen option, or null when there is nothing better than the recorded text. */
export function plainChoice(message: string, chosen: unknown): string | null {
  if (!isObj(chosen)) return null;
  const at = message.match(/at (\d+(?:\.\d+)?)\s?s/)?.[1];
  if (chosen.kind === 'punch-in' && typeof chosen.scale1 === 'number') {
    return `Push in to ${Math.round(chosen.scale1 * 100)}%${at ? ` at ${clock(Number(at))}` : ''}`;
  }
  return null;
}

/** A turned-down option as a person would say it: "scale 1" is no push-in at all. */
export function plainRejected(label: string): string {
  if (/^scale\s*1(\.0+)?$/i.test(label.trim())) return 'No push-in';
  return label;
}
