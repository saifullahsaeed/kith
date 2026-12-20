/**
 * What a temporary view's frames found out about their own size, kept by its pane.
 *
 * A saved canvas keeps a page frame's rested height on the server, and the next index brings it
 * back. A temporary view (an ad-hoc ticket) has nowhere to save anything, so its pane keeps what
 * its frames found while it is open, above the board and Focus alike, and lays the index out
 * with it:
 * - `w`: a page that declared no size (`widens`) widened to its content, once (F2). The artboards
 *   after it on its row move along by as much, so the row never overlaps.
 * - `h`: a page frame's first rested height, so the board fits, and keeps running, the page it
 *   is. Left at its 900px default, a 5000px page leaves the board's idea of the view, and stops
 *   running, as soon as he scrolls down it. Kept once, as the width is (M5): the board refits to
 *   what is kept, and a carousel resting at a new height every few seconds would re-zoom it
 *   every time.
 *
 * Pure: no React.
 */
import type { CanvasIndex } from "@/lib/canvas/api";

export interface Found {
  w?: number;
  h?: number;
}

/** `found` merged into what was found before: a width once, and a height once. */
export function remember(was: Readonly<Record<string, Found>>, file: string, now: Found): Record<string, Found> {
  const prior = was[file] ?? {};
  const next: Found = { ...prior };
  if (now.w !== undefined && prior.w === undefined) next.w = now.w;
  if (now.h !== undefined && prior.h === undefined) next.h = now.h;
  if (next.w === prior.w && next.h === prior.h) return was as Record<string, Found>;
  return { ...was, [file]: next };
}

/** `index` laid out with what its frames found. The same object when nothing applies. */
export function laidOut(index: CanvasIndex, found: Readonly<Record<string, Found>>): CanvasIndex {
  const files = Object.keys(found).filter((file) => index.boards[file]);
  if (!files.length) return index;
  const boards = { ...index.boards };
  for (const file of files) {
    const { w, h } = found[file];
    let board = boards[file];
    if (w !== undefined && board.widens && w > board.w) {
      const by = w - board.w;
      for (const [other, one] of Object.entries(boards)) {
        if (other !== file && one.page === board.page && one.y === board.y && one.x > board.x) {
          boards[other] = { ...one, x: one.x + by };
        }
      }
      board = { ...board, w, widens: false };
    }
    if (h !== undefined && board.expand === "fill") board = { ...board, h };
    boards[file] = board;
  }
  return { ...index, boards };
}
