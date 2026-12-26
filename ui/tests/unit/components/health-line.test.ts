import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import HealthLine from '../../../src/components/HealthLine.svelte';
import { noticeEntries } from '../../../src/lib/noticeLines';

describe('HealthLine', () => {
  it('links only a real output time and keeps diagnostics inside Details', async () => {
    const times: number[] = [];
    const notice = { stage: 'moves', kind: 'warning', message: 'no face track on piece 4', fix: 'technical', t: 100 };
    const { rerender } = render(HealthLine, { entry: noticeEntries([notice])[0], show: (t: number) => times.push(t) });
    expect(screen.getByText('Worth a look')).toBeVisible();
    expect(screen.getByText(/I lost track of your face/)).toBeVisible();
    expect(screen.queryByText(/Watch/)).toBeNull();
    expect(screen.getByText('technical')).not.toBeVisible();
    await fireEvent.click(screen.getByText('Details'));
    expect(screen.getByText('technical')).toBeVisible();
    await rerender({ entry: noticeEntries([{ ...notice, video_t: 21 }])[0] });
    await fireEvent.click(screen.getByText('Watch 0:21'));
    expect(times).toEqual([21]);
  });
});
