/**
 * The canvas beside each chat: which board its column shows.
 *
 * The canvas used to cover the window. You asked for a design, he finished it, and the chat you
 * were talking to him in disappeared under it. Now it opens in the chat's own column, beside the
 * conversation, the way the browser and files do; the column's expand button is full screen.
 *
 * **Keyed by the chat tab** (`chat:<id>`), like the open files in `file-panel.ts`, so two chats
 * side by side each show their own designs. The window-wide overlay store offered one chat
 * another chat's board.
 *
 * **Kept in local storage**, because the column itself is: a column restored with a Canvas tab
 * and nothing to put in it would be a tab that lost its designs. Only the last few chats'
 * boards, and only what reopening one needs — which files, what to call them.
 */
import { create } from "zustand";

import type { OpenBoard } from "@/lib/design/board-overlay";

export type CanvasHost = {
  board: OpenBoard | null;
  /** Bumped on every request to show the canvas, so the column switches to it even when it is
   *  already the board in front. */
  asked: number;
};

const EMPTY: CanvasHost = { board: null, asked: 0 };

const KEY = "kith-canvas-panels";
/** How many chats' boards are remembered. */
const KEPT = 24;

function readStored(): Record<string, CanvasHost> {
  try {
    const held = JSON.parse(localStorage.getItem(KEY) || "{}") as Record<string, OpenBoard>;
    const out: Record<string, CanvasHost> = {};
    for (const [host, board] of Object.entries(held)) {
      if (board && typeof board.board === "string" && Array.isArray(board.designs)) {
        out[host] = { board, asked: 0 };
      }
    }
    return out;
  } catch {
    return {};
  }
}

function write(hosts: Record<string, CanvasHost>): void {
  try {
    const kept = Object.entries(hosts)
      .filter(([, one]) => one.board)
      .slice(-KEPT)
      .map(([host, one]) => [host, one.board]);
    localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(kept)));
  } catch {
    /* a remembered board is a convenience, not the work */
  }
}

type CanvasPanelState = {
  hosts: Record<string, CanvasHost>;
  /** Put a board in `host`'s column. */
  show: (host: string, board: OpenBoard) => void;
};

export const useCanvasPanel = create<CanvasPanelState>((set, get) => ({
  hosts: readStored(),
  show: (host, board) => {
    const was = get().hosts[host] ?? EMPTY;
    // Re-inserted, so the most recently shown is last and the oldest is what `write` drops.
    const { [host]: _old, ...rest } = get().hosts;
    void _old;
    const hosts = {
      ...rest,
      [host]: { board, asked: was.asked + 1 },
    };
    write(hosts);
    set({ hosts });
  },
}));

/** A column's canvas. A stable empty answer for a column that has none. */
export function useCanvasHost(host: string): CanvasHost {
  return useCanvasPanel((state) => state.hosts[host] ?? EMPTY);
}
