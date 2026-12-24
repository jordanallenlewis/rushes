import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import safeSetKeys from '../../../mock/safe-set-keys.json';
import WhereStepsRun from '../../../src/components/WhereStepsRun.svelte';
import { emptyRun, type RunView } from '../../../src/lib/runModel';
import { DEVICE_STAGES, deviceSet, stageDevices } from '../../../src/lib/stageDevices.svelte';

function run(): RunView {
  const r = emptyRun();
  r.take = 'take1';
  r.order = ['transcribe', 'matte', 'render'];
  return r;
}

describe('WhereStepsRun (#93)', () => {
  afterEach(() => {
    cleanup();
    for (const s of DEVICE_STAGES) stageDevices.set('take1', s, 'auto');
  });

  it('keeps every select disabled on a server without the capability', () => {
    render(WhereStepsRun, { run: run(), lastSecs: {}, onclose: vi.fn() });
    for (const s of screen.getAllByRole('combobox')) expect(s).toBeDisabled();
    expect(screen.getByText('This server cannot choose a device per step yet.')).toBeVisible();
  });

  it('names this computer and all candidates for remote work', () => {
    const names = { local: 'Desk', workers: [{ name: 'Blue', address: '' }, { name: 'Green', address: '' }] };
    render(WhereStepsRun, { run: run(), lastSecs: {}, onclose: vi.fn(), live: true, names });
    const choice = screen.getByRole('combobox', { name: 'Device for Person cut-out' });
    expect(choice).toHaveTextContent('Desk · CPU');
    expect(choice).toHaveTextContent('Desk · GPU');
    expect(choice).toHaveTextContent('Blue, Green');
  });

  it('chooses a device per step and the next run sends it as a reviewed set key', async () => {
    render(WhereStepsRun, { run: run(), lastSecs: {}, onclose: vi.fn(), live: true });
    const matte = screen.getByRole('combobox', { name: 'Device for Person cut-out' });
    expect(matte).toBeEnabled();
    // render's delivery encode can go to the remote worker's encoder (#702)
    expect(screen.getByRole('combobox', { name: 'Device for Render' })).toBeEnabled();
    await fireEvent.change(matte, { target: { value: 'cpu' } });
    expect(deviceSet('take1')).toEqual(['hardware.where.matte=cpu']);
    expect(deviceSet('other')).toEqual([]);
    for (const s of DEVICE_STAGES) expect(safeSetKeys).toContain(`hardware.where.${s}`);
    await fireEvent.change(matte, { target: { value: 'auto' } });
    expect(deviceSet('take1')).toEqual([]);  // Auto sends nothing
  });
});
