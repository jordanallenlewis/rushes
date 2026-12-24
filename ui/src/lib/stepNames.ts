// What the studio calls each step of the pipeline: the one table for every page (docs/design/GLOSSARY.md, "Step names
// on screen"). The server sends its own names (`matte`); they stay in requests, logs and commands, never on a page.
import table from './step-names.json';

export const STEPS: Record<string, { name: string; doing: string }> = table;
const known = (step: string) => (Object.hasOwn(STEPS, step) ? STEPS[step] : null);

/** "Person cut-out". A step of a newer server reads as words: `eye_contact` is "Eye contact". */
export function stepName(step: string): string {
  const words = step.replaceAll('_', ' ');
  return known(step)?.name ?? words.charAt(0).toUpperCase() + words.slice(1);
}
/** The name inside a sentence, without "the": "person cut-out", "B-roll". */
export const stepLower = (step: string): string => stepName(step).replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase());
export const stepInSentence = (step: string): string => `the ${stepLower(step)}`;
/** What it is doing while it runs; null for a step that is not in the table. */
export const stepDoing = (step: string): string | null => known(step)?.doing ?? null;
