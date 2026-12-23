// The keyed commands of every screen, so that the Shortcuts settings can list and rebind them while the screen is not
// open. A screen still registers its own commands; a unit test keeps this list equal to what the screens register.
import type { Known } from './commands.svelte';

export const SCREEN_SHORTCUTS: Known[] = [
  { id: 'projects.select-all', title: 'Select every project', group: 'Projects', keys: 'Mod+A', where: 'projects' },

  { id: 'profiles.save', title: 'Save the profile as…', group: 'Profiles', keys: 'Mod+S', where: 'profiles' },

  { id: 'view.run', title: 'Run view', group: 'Project', keys: '1', where: 'project' },
  { id: 'view.review', title: 'Review view', group: 'Project', keys: '2', where: 'project' },
  { id: 'view.outputs', title: 'Outputs: everything the run made', group: 'Project', keys: '3', where: 'project' },
  { id: 'view.storyboard', title: 'Storyboard view', group: 'Project', keys: '4', where: 'project' },
  { id: 'panel.inspector', title: 'Show or hide the inspector', group: 'Project', keys: 'Mod+Alt+I / I', where: 'project' },
  { id: 'run.pause', title: 'Pause or resume this run', group: 'Run', keys: 'P', where: 'project' },
  { id: 'run.open-folder', title: 'Open the output folder', group: 'Run', keys: 'O', where: 'project' },

  { id: 'board.play', title: 'Play or pause', group: 'Storyboard', keys: 'Space / K', where: 'storyboard' },
  { id: 'board.previous', title: 'Previous part', group: 'Storyboard', keys: 'ArrowLeft', where: 'storyboard' },
  { id: 'board.next', title: 'Next part', group: 'Storyboard', keys: 'ArrowRight', where: 'storyboard' },
  { id: 'board.remove', title: 'Remove the part, or bring it back', group: 'Storyboard', keys: 'Delete / Backspace', where: 'storyboard' },
  { id: 'board.earlier', title: 'Move the part earlier', group: 'Storyboard', keys: 'Alt+ArrowLeft', where: 'storyboard' },
  { id: 'board.later', title: 'Move the part later', group: 'Storyboard', keys: 'Alt+ArrowRight', where: 'storyboard' },
  { id: 'board.end-earlier', title: 'End the part one word earlier', group: 'Storyboard', keys: 'Shift+ArrowLeft', where: 'storyboard' },
  { id: 'board.end-later', title: 'End the part one word later', group: 'Storyboard', keys: 'Shift+ArrowRight', where: 'storyboard' },
  { id: 'board.start-earlier', title: 'Start the part one word earlier', group: 'Storyboard', keys: 'Alt+Shift+ArrowLeft', where: 'storyboard' },
  { id: 'board.start-later', title: 'Start the part one word later', group: 'Storyboard', keys: 'Alt+Shift+ArrowRight', where: 'storyboard' },
  { id: 'board.undo', title: 'Undo', group: 'Storyboard', keys: 'Mod+Z / U', where: 'storyboard' },
  { id: 'board.redo', title: 'Redo', group: 'Storyboard', keys: 'Mod+Shift+Z / Mod+Y', where: 'storyboard' },
  { id: 'board.history', title: 'Show or hide the history', group: 'Storyboard', keys: 'H', where: 'storyboard' },

  { id: 'run.preview', title: 'Play or pause the preview', group: 'Run', keys: 'Space', where: 'run' },
  { id: 'run.live', title: 'Jump to the live frame', group: 'Run', keys: 'L', where: 'run' },
  { id: 'run.details', title: 'Show or hide run details', group: 'Run', keys: 'G', where: 'run' },
  { id: 'run.sign-off', title: 'Sign off when the run needs you', group: 'Run', keys: 'S', where: 'run' },
  { id: 'run.rerun-stage', title: 'Re-run the selected stage in Details', group: 'Run', keys: 'R', where: 'run' },

  { id: 'review.play', title: 'Play or pause', group: 'Review', keys: 'Space / K', where: 'review' },
  { id: 'review.back', title: 'Back 5 seconds', group: 'Review', keys: 'J', where: 'review' },
  { id: 'review.forward', title: 'Forward 5 seconds', group: 'Review', keys: 'L', where: 'review' },
  { id: 'review.frame', title: 'One frame back or forward', group: 'Review', keys: ', / . / ArrowLeft / ArrowRight', where: 'review', fixed: true },
  { id: 'review.second', title: 'One second back or forward', group: 'Review', keys: 'Shift+ArrowLeft / Shift+ArrowRight', where: 'review', fixed: true },
  { id: 'review.previous', title: 'Previous decision', group: 'Review', keys: 'ArrowUp', where: 'review' },
  { id: 'review.next', title: 'Next decision', group: 'Review', keys: 'ArrowDown', where: 'review' },
  { id: 'review.keep', title: 'Keep decision', group: 'Review', keys: 'A', where: 'review' },
  { id: 'review.reject', title: 'Reject decision', group: 'Review', keys: 'R / X', where: 'review' },
  { id: 'review.note', title: 'Note at the playhead', group: 'Review', keys: 'N', where: 'review' },
  { id: 'review.direct', title: 'Direct the agent in plain words', group: 'Review', keys: 'D', where: 'review' },
  { id: 'review.before-after', title: 'Before / after', group: 'Review', keys: 'B', where: 'review' },
  { id: 'review.source', title: 'Draft or master', group: 'Review', keys: 'M', where: 'review' },
  { id: 'review.skim', title: 'Skim: point at the timeline to look ahead', group: 'Review', keys: 'S', where: 'review' },
  { id: 'review.undo', title: 'Undo a decision edit', group: 'Review', keys: 'Mod+Z / U', where: 'review' },
  { id: 'review.redo', title: 'Redo', group: 'Review', keys: 'Mod+Shift+Z / Mod+Y', where: 'review' },
  { id: 'review.save', title: 'Save feedback', group: 'Review', keys: 'Mod+S', where: 'review' },
  { id: 'review.zoom-in', title: 'Zoom the picture in', group: 'Review', keys: '+ / =', where: 'review' },
  { id: 'review.zoom-out', title: 'Zoom the picture out', group: 'Review', keys: '-', where: 'review' },
  { id: 'review.fit', title: 'Fit the picture', group: 'Review', keys: '0', where: 'review' },

  { id: 'outputs.export', title: 'Export the selected output…', group: 'Outputs', keys: 'Mod+E', where: 'outputs' },
  { id: 'outputs.reveal', title: 'Reveal the selected output in its folder', group: 'Outputs', keys: 'Mod+Shift+R', where: 'outputs' },
  { id: 'outputs.copy-path', title: 'Copy the path of the selected output', group: 'Outputs', keys: 'Mod+Shift+C', where: 'outputs' },
  { id: 'outputs.play', title: 'Play or pause', group: 'Outputs', keys: 'Space / K', where: 'outputs' },
  { id: 'outputs.peek', title: 'Peek: the selected picture at full size', group: 'Outputs', keys: 'Space', where: 'outputs' },
];
