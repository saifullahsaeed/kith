/**
 * The board, over the conversation that produced it.
 *
 * Opened from the thread — a `show_canvas` result, a design thumbnail — or by him, through the
 * showing state. Every opener hands it everything it needs: which board (and so which
 * arrangement file), the designs on it, and the project their paths are anchored to. It used to
 * look a task up here for the list of designs; there are no tasks any more, and the designs come
 * with the request.
 *
 * Covering the pane rather than splitting it: a board is for comparing six things at 34%, and a
 * 400px column would make that the same unreadable strip the editor already was.
 */
import { X } from "lucide-react";
import { Suspense, useEffect } from "react";

import { useBoardOverlay } from "@/lib/design/board-overlay";
import { lazyScreen } from "@/lib/lazy-screen";
import { looksLikeADesign } from "@/lib/design/detect";
import { useShowing } from "@/lib/design/use-showing";

/**
 * The board and its editor, fetched when a board first opens (or when the window is idle — it is
 * on the workspace's warm list). It was in the entry chunk: the arrangement canvas, the editor,
 * the inspector and `html-to-image`, parsed on every launch for a screen most launches never
 * open. The *preview* of a design (`DesignView`) stays eager — it draws inline in the thread.
 */
export const DesignBoardPage = lazyScreen(() =>
  import("@/components/design/design-board-page").then((m) => m.DesignBoardPage),
);

export function BoardOverlay() {
  // He can open this himself — `show_canvas` sets a small piece of state and this is what
  // notices. Listened for here rather than at the app root because this is the thing that
  // draws the result, and a listener somewhere else would be a second place to look.
  useShowing();

  const open = useBoardOverlay((state) => state.open);
  const hide = useBoardOverlay((state) => state.hide);

  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") hide();
    };
    addEventListener("keydown", escape);
    return () => removeEventListener("keydown", escape);
  }, [open, hide]);

  if (!open) return null;

  const designs = open.designs.filter((one) => looksLikeADesign("file", one.file));

  return (
    <div className="absolute inset-0 z-40 flex flex-col bg-background">
      {/* A full-window overlay covers the app header, so it inherits the header's obligation:
          reserve the traffic lights' room, and be draggable like a title bar. See the contract
          in `index.css` — "New full-window overlay? It needs .window-controls-gap on its top
          bar." This one did not, and the lights sat on top of the design's title. */}
      <div className="window-drag-region window-controls-gap flex shrink-0 items-center gap-3 border-b border-border/70 px-4 py-2">
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium">{open.title || "Canvas"}</div>
          <div className="truncate text-xs text-muted-foreground">
            {designs.length} design{designs.length === 1 ? "" : "s"} · Esc to close
          </div>
        </div>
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
        {/* Keyed by the board, so opening another one starts from its own file rather than
            carrying an arrangement in progress across — and writing it to the wrong path. */}
        <Suspense fallback={<div className="text-muted-foreground flex h-full items-center justify-center text-ui">Opening the canvas…</div>}>
          <DesignBoardPage key={open.board} board={open.board} projectId={open.projectId} designs={designs} />
        </Suspense>
      </div>
    </div>
  );
}
