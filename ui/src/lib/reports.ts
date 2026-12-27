// The anonymous usage reports in words. Pure, so each state is unit tested.
import type { TelemetryStatus } from './types';

/** What the switch shows: a choice for later while nobody collects reports, else whether reports may really go. */
export const reportsOn = (s: TelemetryStatus): boolean => s.enabled && !s.notice_due;

/** One line above the switch when it does not say it all. */
export function reportsLine(s: TelemetryStatus): string {
  if (!s.collecting) return 'Nothing is sent yet. When reports start, this switch decides.';
  if (s.notice_due) return 'Nothing is sent before you say yes.';
  return s.enabled && !s.sending ? s.why : '';
}
