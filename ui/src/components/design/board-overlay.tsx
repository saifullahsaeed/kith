/**
 * The canvas, over the window — only for a request that comes from no chat.
 *
 * A canvas opens in the chat's column, where it sits beside the conversation (`canvas-panel.tsx`).
 * With no chat there is no column, so this covers the window with the same `CanvasPane` and Esc
 * closes it. It holds no canvas logic of its own: the pane reads the store's `""` host, so
 * frames, focus, Play, picks and the switcher are the ones a column has.
 *
 * Esc closes it only when nothing nearer has taken the key: Play, focus and a note being edited
 * each use Escape to step back and mark it handled first.
 */
import { X } from "lucide-react";
import { useEffect, useRef } from "react";

import { CanvasPane } from "@/components/canvas/canvas-pane";
import { useBoardOverlay, WINDOW_HOST } from "@/lib/design/board-overlay";

export function BoardOverlay() {
  const open = useBoardOverlay((state) => state.canvas !== null);
  const hide = useBoardOverlay((state) => state.hide);
  const root = useRef<HTMLDivElement | null>(null);

  // It covers the chat, so it takes the keyboard from it: left in the composer under it, keys
  // would type into a box no one can see, and its editor claims Escape before this sees it.
  // Given back to whatever had it once it closes.
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    root.current?.focus({ preventScroll: true });
    return () => before?.focus({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) hide();
    };
    addEventListener("keydown", escape);
    return () => removeEventListener("keydown", escape);
  }, [open, hide]);

  if (!open) return null;

  return (
    <div ref={root} tabIndex={-1} className="absolute inset-0 z-40 flex flex-col bg-background outline-none">
      {/* A full-window overlay covers the app header, so it inherits the header's obligation:
          reserve the traffic lights' room, and be draggable like a title bar. See the contract
          in `index.css` — "New full-window overlay? It needs .window-controls-gap on its top
          bar." */}
      <div className="window-drag-region window-controls-gap flex shrink-0 items-center justify-end gap-3 border-b border-border/70 px-4 py-1">
        <span className="text-muted-foreground text-ui-sm">Esc to close</span>
        <button
          type="button"
          onClick={hide}
          aria-label="Close the canvas"
          className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="min-h-0 flex-1">
        <CanvasPane host={WINDOW_HOST} />
      </div>
    </div>
  );
}
