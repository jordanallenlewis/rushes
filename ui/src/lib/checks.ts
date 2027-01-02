import type { CheckCounts } from './types';

const warningLabel = (n: number) => `${n} ${n === 1 ? 'warning' : 'warnings'}`;

export function checkLabel(checks: CheckCounts | null): string {
  if (checks?.failed) return `${checks.failed} ${checks.failed === 1 ? 'check' : 'checks'} failed`;
  if (checks?.warned) return warningLabel(checks.warned);
  return checks?.passed ? 'Done · checks passed' : 'Checks needed';
}

export function checkLine(checks: CheckCounts): string {
  const { passed, warned, failed } = checks;
  const total = passed + warned + failed;
  if (!total) return 'Checks needed';
  const counts = `${passed} of ${total} checks passed`;
  return warned ? `${counts} · ${warningLabel(warned)}` : counts;
}

/** The individual rows in out/qa.json. Warn-only checks also have a false gate. */
export function reportChecks(report: Record<string, unknown>) {
  const { gates, warned = [], failed } = report;
  if (!gates || typeof gates !== 'object' || Array.isArray(gates) || !Array.isArray(warned)) return null;
  const entries = Object.entries(gates);
  if (!entries.length || entries.some(([, ok]) => typeof ok !== 'boolean')) return null;
  const rows = entries.map<{ name: string; result: keyof CheckCounts }>(([name, ok]) => ({
    name, result: ok ? 'passed' : warned.includes(name) ? 'warned' : 'failed',
  }));
  const counts = { passed: 0, warned: 0, failed: 0 };
  for (const row of rows) counts[row.result]++;
  if (report.pass !== (counts.failed === 0) || counts.warned !== warned.length) return null;
  if (failed !== undefined && (!Array.isArray(failed) || failed.length !== counts.failed || rows.some(r => r.result === 'failed' && !failed.includes(r.name)))) return null;
  return { rows, counts };
}
