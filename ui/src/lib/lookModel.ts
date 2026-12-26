// The look of a video as the dialog shows it: questions first, and what the person answered.
import type { LookRow } from './types';

/** Row id to the id of a choice, a colour, or 'leave'. Only what differs from what was read. */
export type LookAnswers = Record<string, string>;

/** What could not be read well comes first, then the rest in the order it was read. */
export function inOrder(rows: LookRow[]): { asks: LookRow[]; rest: LookRow[] } {
  return { asks: rows.filter((r) => r.ask), rest: rows.filter((r) => !r.ask) };
}

export function answersOf(now: LookAnswers, row: LookRow, value: string): LookAnswers {
  const next = { ...now };
  if (value === row.pick) delete next[row.id]; else next[row.id] = value;
  return next;
}

export function sureWord(row: LookRow): string {
  return row.ask ? 'Not sure' : row.sure >= 0.9 ? 'Very sure' : 'Quite sure';
}
