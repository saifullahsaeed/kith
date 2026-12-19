/**
 * The canvas, in the chat's column.
 *
 * Every way of opening a board goes through `showCanvasIn` / `useShowCanvas`: his `design` show,
 * the canvas strip under a reply, a design card in a tool result, and the column's own Canvas
 * tab. Each puts the board in the chat's column (`lib/design/canvas-panel.ts`) and attaches the
 * Canvas panel there; the column's expand button takes it to the whole tab and Esc brings it
 * back. Outside any chat there is no column, and the window-wide overlay is the fallback — the
 * same rule files follow.
 */
import { Palette } from "lucide-react";
import { Suspense, useCallback } from "react";

import { DesignBoardPage } from "@/components/design/board-overlay";
import { useLayout } from "@/components/shell/layout/store";
import { useBoardOverlay, type OpenBoard } from "@/lib/design/board-overlay";
import { useColumnWiden } from "@/lib/column";
import { useCanvasHost, useCanvasPanel } from "@/lib/design/canvas-panel";
import { looksLikeADesign } from "@/lib/design/detect";
import { useFileHost } from "@/lib/file-panel";

/** The chat a host key names: `chat:<id>` → `<id>`. */
function chatOf(host: string): string {
  return host.startsWith("chat:") ? host.slice("chat:".length) : "";
}

/** Put `board` in the column of the chat tab `host`, and bring the Canvas tab forward. */
export function showCanvasIn(host: string, board: OpenBoard, full = false): void {
  const chat = chatOf(host);
  if (!chat) {
    useBoardOverlay.getState().show(board);
    return;
  }
  useCanvasPanel.getState().show(host, board);
  useLayout.getState().attach(host, { surface: "canvas", conversationId: chat });
  if (full) useColumnWiden.getState().widen(host);
}

/**
 * The chat tab a turn's request belongs to: the tab holding that conversation, the tab showing it
 * as one of its agents, or the tab of the chat at the top of its tree — an agent's design is that
 * chat's work, whether or not anyone opened the agent. "" when none of those is open — and then
 * nothing is opened, because a board popping up beside a chat you are in, about a different one,
 * is worse than none.
 */
export function hostForConversation(
  conversation: string,
  chats: readonly string[],
  views: Record<string, { open: string[] } | undefined>,
  root = "",
): string {
  if (!conversation) return "";
  if (chats.includes(conversation)) return `chat:${conversation}`;
  const showing = chats.find((one) => views[one]?.open.includes(conversation));
  if (showing) return `chat:${showing}`;
  return root && chats.includes(root) ? `chat:${root}` : "";
}

/** How to open a board from here: in this chat's column, or over the window outside a chat. */
export function useShowCanvas(): (board: OpenBoard, full?: boolean) => void {
  const host = useFileHost()?.host ?? "";
  return useCallback((board: OpenBoard, full?: boolean) => showCanvasIn(host, board, full), [host]);
}

/** The Canvas tab's body: the board this chat last showed. */
export function CanvasPanel({ host }: { host: string }) {
  const { board } = useCanvasHost(host);

  if (!board) {
    return (
      <div className="text-muted-foreground flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
        <Palette className="size-5 opacity-60" aria-hidden />
        <p className="text-ui">Nothing on the canvas yet.</p>
        <p className="text-muted-foreground/75 text-ui-sm">Designs he shows you in this chat open here.</p>
      </div>
    );
  }

  const designs = board.designs.filter((one) => looksLikeADesign("file", one.file));
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="border-border/70 flex h-toolbar shrink-0 items-center gap-2 border-b px-3">
        <span className="min-w-0 flex-1 truncate text-ui-sm font-medium">{board.title || "Canvas"}</span>
        <span className="text-muted-foreground shrink-0 text-ui-xs tabular-nums">
          {designs.length} design{designs.length === 1 ? "" : "s"}
        </span>
      </div>
      <div className="min-h-0 flex-1">
        {/* Keyed by the board, so opening another starts from its own arrangement file rather
            than carrying one in progress across and writing it to the wrong path. */}
        <Suspense
          fallback={
            <div className="text-muted-foreground flex h-full items-center justify-center text-ui">Opening the canvas…</div>
          }
        >
          <DesignBoardPage key={board.board} board={board.board} projectId={board.projectId} designs={designs} />
        </Suspense>
      </div>
    </div>
  );
}
