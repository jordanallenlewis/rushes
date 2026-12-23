import type { BoardSession } from './boardSession.svelte';
import { promiseOf, place, TITLE_MOST } from './storyboard';

export interface BoardQuestion {
  id: string; current: string; label: string; ask: string; options: string[]; fallback: string; important: boolean;
  choose?: (value: string) => void;
}

// Return choices in conversation order so storyboard and run questions share one composer.
export function boardQuestions(board: BoardSession): BoardQuestion[] {
  if (!board.now || !board.doc) return [];
  const parts = board.now.parts.filter(p => p.keep);
  const titles = promiseOf(board.doc, board.now.title).titles;
  const questions: BoardQuestion[] = [];
  if (parts.length > 1) questions.push({
    id: 'opening', current: board.names[parts[0].id], label: 'Opening', ask: 'Which part should open the video?',
    options: parts.slice(0, 3).map(p => board.names[p.id]), important: true,
    fallback: 'I kept the opening with “' + board.names[parts[0].id] + '”.',
    choose(value) {
      const first = parts.find(p => board.names[p.id] === value)!;
      const ranks = place(board.now!.parts, first.id, 0);
      board.edit(`Opened with “${value}”`, Object.fromEntries(Object.entries(ranks).map(([key, rank]) => [`order/${key}`, { rank }])));
    },
  });
  questions.push({
    id: 'title', current: board.now.title, label: 'Title', ask: 'What should we call it?', important: false,
    options: [...new Set([board.now.title, ...titles].filter(Boolean))],
    fallback: 'I kept the title “' + board.now.title + '”.',
    choose(value) {
      const title = value.replace(/\s+/g, ' ').trim().slice(0, TITLE_MOST);
      board.edit(`Changed the title to “${title}”`, { title });
    },
  });
  for (const part of parts.slice(1)) questions.push({
    id: part.id, current: 'Keep it', label: 'Story', ask: `Keep “${board.names[part.id]}” in the story?`,
    options: ['Keep it', 'Leave it out'], fallback: '', important: false,
    choose(value) {
      if (value === 'Leave it out') board.edit(`Removed “${board.names[part.id]}”`, { [`beats/${part.id}/keep`]: { keep: false } });
    },
  });
  board.doc.questions.forEach((q, i) => questions.push({
    id: 'board-' + i, current: 'Keep the plan', label: 'Plan', ask: q.ask, options: ['Keep the plan', 'Revisit this'],
    fallback: 'I kept the proposed plan.', important: !!q.beat,
  }));
  return questions;
}
