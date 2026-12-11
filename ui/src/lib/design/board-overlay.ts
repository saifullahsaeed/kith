/**
 * Which board is open over the conversation, if any.
 *
 * The board existed and was three clicks away — control panel, tasks, the task, open board — which
 * was the same as not existing. He finishes four designs *in the chat*, and what the chat showed
 * was a paragraph about four files. The work and the surface for looking at the work were in
 * different rooms.
 *
 * A store rather than props because the two ends are far apart and neither owns the other: the
 * thing that opens a board is a tool result rendered deep inside a message, and the thing that
 * draws it has to sit above the whole pane. Threading a callback between them would mean every
 * component in between knowing about designs.
 */
import { create } from "zustand";

/** One design on an open board: its file, and what to call it. */
export interface ShownDesign {
  file: string;
  title: string;
}

export interface OpenBoard {
  /**
   * Which board this is, and so which arrangement file it reads and writes:
   * `boards/<board>.board.json`. `"chat-<id>"` for a conversation's (what `show_canvas` opens
   * now), `"task-<id>"` for one from before the project board was removed — the same file those
   * always used, so an old arrangement still loads.
   */
  board: string;
  projectId: number | null;
  /** What to call it — the note he showed it with, when he gave one. */
  title?: string;
  /** The designs on it. Carried rather than looked up: there is no task to ask any more. */
  designs: ShownDesign[];
}

export const useBoardOverlay = create<{
  open: OpenBoard | null;
  show: (board: OpenBoard) => void;
  hide: () => void;
}>((set) => ({
  open: null,
  show: (board) => set({ open: board }),
  hide: () => set({ open: null }),
}));
