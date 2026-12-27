import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import UsageReports from '../../src/components/UsageReports.svelte';
import { app, hashFor, parseHash } from '../../src/lib/app.svelte';
import { reportsLine, reportsOn } from '../../src/lib/reports';
import { setupSteps } from '../../src/lib/setup';
import type { TelemetryStatus } from '../../src/lib/types';

const status = (o: Partial<TelemetryStatus> = {}): TelemetryStatus => ({ collecting: true, enabled: true, sending: true, why: '', notice_due: false, waiting: 0, id: 'a'.repeat(32), ...o });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('usage reports', () => {
  it('are a step of the setup only when somebody collects them, and the only one after an update', () => {
    expect(setupSteps(false, false).map((s) => s.id)).toEqual(['hardware', 'ai', 'footage']);
    expect(setupSteps(true, false).map((s) => s.id)).toEqual(['hardware', 'ai', 'reports', 'footage']);
    expect(setupSteps(true, true).map((s) => s.id)).toEqual(['reports']);
    expect(parseHash('#/setup/reports')).toMatchObject({ view: 'setup', section: 'reports' });
    expect(hashFor({ view: 'setup', section: 'reports' })).toBe('#/setup/reports');
    expect(parseHash('#/setup/other').section).toBeUndefined();
  });

  it('the switch is on only when reports may go, and the line says why not', () => {
    expect(reportsOn(status())).toBe(true);
    expect(reportsLine(status())).toBe('');
    expect(reportsOn(status({ notice_due: true, sending: false }))).toBe(false);
    expect(reportsLine(status({ collecting: false, sending: false }))).toContain('Nothing is sent yet. When reports start, this switch decides.');
    expect(reportsLine(status({ sending: false, why: 'DO_NOT_TRACK is set, so nothing is sent.' }))).toContain('DO_NOT_TRACK');
    expect(reportsLine(status({ enabled: false, sending: false, why: 'You switched reports off.' }))).toBe('');
  });

  it('saves at once in the settings, shows the exact text and replaces the id', async () => {
    const text = '{"schema":"rushes.telemetry/1"}\n';
    vi.spyOn(app.client, 'telemetry').mockResolvedValue(status());
    const save = vi.spyOn(app.client, 'setTelemetry').mockImplementation(async (b) => (b.enabled === false ? status({ enabled: false, id: null }) : status({ id: 'b'.repeat(32) })));
    vi.spyOn(app.client, 'telemetryReport').mockResolvedValue({ kind: 'last', reports: [text] });
    render(UsageReports);
    const sw = screen.getByRole('switch', { name: 'Send anonymous usage reports' });
    await waitFor(() => expect(sw).toBeEnabled());
    await fireEvent.click(screen.getByRole('button', { name: 'Show exactly what' }));
    expect((await screen.findByLabelText('The text of the report')).textContent).toBe(text);
    await fireEvent.click(screen.getByRole('button', { name: 'Reset id' }));
    expect(save).toHaveBeenLastCalledWith({ reset: true });
    await waitFor(() => expect(sw).toHaveAttribute('aria-disabled', 'false'));
    await fireEvent.click(sw);
    expect(save).toHaveBeenLastCalledWith({ enabled: false });
    await waitFor(() => expect(sw).toHaveAttribute('aria-checked', 'false'));
    expect(screen.getByRole('button', { name: 'Reset id' })).toBeDisabled();
  });

  it('a choice that was not saved is not shown as saved', async () => {
    vi.spyOn(app.client, 'telemetry').mockResolvedValue(status());
    vi.spyOn(app.client, 'setTelemetry').mockRejectedValue(new Error('no'));
    const said = vi.spyOn(app, 'error').mockImplementation(() => undefined);
    render(UsageReports);
    const sw = screen.getByRole('switch');
    await waitFor(() => expect(sw).toBeEnabled());
    await fireEvent.click(sw);
    await waitFor(() => expect(said).toHaveBeenCalled());
    expect(sw).toHaveAttribute('aria-checked', 'true');
  });
});
