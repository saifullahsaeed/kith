/**
 * The canvas over the window, for a request that comes from no chat.
 *
 * A canvas opens in the chat's column (`canvas-panel.ts`). Outside any chat there is no column, so
 * this is the fallback: the same canvas, the same pane, covering the window until Esc. It used to
 * be a board of its own with its own arrangement files; it is now only *whether* a canvas is
 * over the window and which one.
 *
 * **One store for the contents.** The pane reads its canvas, focus and request counter from the
 * per-chat store under the host `""`, so frames, picks, focus and Play behave exactly as in a
 * column. This store holds what that store can't say: that the window is covered. It is a mirror
 * of the canvas rather than a second owner: switching canvases from the pane's own title control
 * writes the column store, and the mirror follows.
 */
import { create } from "zustand";

import { useCanvasPanel, type CanvasFocus, type CanvasRef } from "@/lib/design/canvas-panel";

/** The pane's host key when it has no chat. */
export const WINDOW_HOST = "";

export const useBoardOverlay = create<{
  /** The canvas over the window, or null when nothing is. */
  canvas: CanvasRef | null;
  show: (canvas: CanvasRef, focus?: CanvasFocus) => void;
  hide: () => void;
}>((set) => ({
  canvas: null,
  show: (canvas, focus) => {
    useCanvasPanel.getState().show(WINDOW_HOST, canvas, focus);
    set({ canvas });
  },
  hide: () => set({ canvas: null }),
}));

// The pane's own canvas switcher changes the canvas in the column store; keep the mirror true.
useCanvasPanel.subscribe((state) => {
  const held = state.hosts[WINDOW_HOST]?.canvas;
  const { canvas } = useBoardOverlay.getState();
  if (canvas && held && held !== canvas) useBoardOverlay.setState({ canvas: held });
});
