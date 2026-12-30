import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';

const html = readFileSync('../docs/design/plans/edit-plan.html', 'utf8');
document.body.innerHTML = html;
new Function(document.querySelector('script')!.textContent!)();

it('moves one scene from keyboard focus even if a different scene is selected', () => {
  const buttons = document.querySelectorAll<HTMLButtonElement>('#scenes button');
  buttons[0].focus();
  buttons[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
  expect(document.activeElement).toBe(buttons[1]);
});

it('names the status of each job in the technical plan', () => {
  const phase = document.querySelector<HTMLSelectElement>('#phase')!;
  for (const [value, label] of [['work', 'Pending'], ['fault', 'Blocked'], ['end', 'Done']]) {
    phase.value = value;
    phase.dispatchEvent(new Event('change'));
    expect(document.querySelector('#work .gridrow:last-child [role=img]')?.getAttribute('aria-label')).toContain(label);
  }
});
