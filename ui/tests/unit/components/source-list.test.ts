import { render, screen, within } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import SourceList from '../../../src/components/SourceList.svelte';

describe('SourceList', () => {
  it('labels a confirmed main video', () => {
    render(SourceList, { sources: [{ file: 'wide.mp4', role: 'main', from: 'ingest' }] });
    expect(screen.getByText('Main video')).toBeTruthy();
  });

  it('does not label a guessed main video', () => {
    const { container } = render(SourceList, { sources: [{ file: 'wide.mp4', role: 'main', from: 'name' }] });
    expect(within(container).queryByText(/Main/)).toBeNull();
    expect(within(container).getByText('wide.mp4')).toBeTruthy();
  });
});
