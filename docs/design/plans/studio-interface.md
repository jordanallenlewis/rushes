# Studio interface: what the audit found and what to change

An audit of the studio on 13 pages, at 1920 and 1280 px wide, in the light theme and on a 390 px phone, with an
accessibility scan of each. It builds on the plan in #1146 and keeps the look in [DESIGN.md 8.10](../DESIGN.md).

## What was wrong, most important first

1. **The picture had too little room on a laptop.** At 1280 px the full sidebar and the decision list left the video a
   small part of the window, although it is what people came to judge.
2. **States looked alike.** Done, waiting and not started were the same dot in different greys.
3. **Pages did not say where you were.** Titles were 13, 15, 18 or 22 px, or hidden. Review and Outputs had no main
   heading, and project pages had no main region, so a screen reader could not jump to the content.
4. **The review led the answer.** Keep was a filled button and Reject was not.
5. **The screen said things that were not true yet.** "0 kept" showed before the decisions had loaded, and a changed AI
   job choice looked as if it already counted.
6. **Words on the timeline were cut to pieces**, and bars were too thin to hit.
7. **Project cards were small, with gaps and a file list** that made every row a different height.
8. **Deleting counted edits as projects**, and throwing a draft taste away could not be undone.
9. **Light panes beside the picture** changed how its brightness looked.

## Done

| Finding | Change |
|---|---|
| 1 | An open project folds the sidebar to a rail below 1400 px. The decision column takes only what it needs. On a phone the picture keeps its own shape. |
| 2 | `StateMark`: a tick, a ring, a beating dot, a warning icon or a grey dot, the same on Projects, in the sidebar and in the toolbar |
| 3 | One 22 px title, one `h1` and one `main` on every page, headings in order, and "Skip to content" as the first Tab stop |
| 4 | Keep and Reject look the same until one is chosen |
| 5 | Rows of a loading shape until the decisions are there; "Not saved yet. Your old choices are still in use." |
| 6 | Words are written only where they fit; bars are 20 px |
| 7 | Cards from 420 px (300 px on a tablet) with one line of facts, all the same height |
| 8 | Several edits of one project are one project to delete; Undo for a discarded draft taste |
| 9 | The picture stands on one near-black ground (`--c-media-bg`) in both themes |

The AI job choices keep their Save button on purpose. Everything else in Settings is saved at once, but these decide
what may leave the computer, so nothing changes before you say so.

## Still open

- One Edit page and one Export page instead of four views (#1151).
- The keyboard hint inside the Search button is not part of its spoken name. The accessibility scan reports it; saying
  "Search" works.
- The accessibility scan is not part of the test suite yet.
