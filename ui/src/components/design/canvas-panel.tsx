/**
 * The canvas, in the chat's column.
 *
 * Every way of opening a canvas goes through `showCanvasIn` / `useShowCanvas`: his `canvas` open
 * (and the old `design` show), the canvas strip under a reply, a design card in a tool result,
 * and the column's own Canvas tab. Each puts the canvas in the chat's column
 * (`lib/design/canvas-panel.ts`) and attaches the Canvas panel there; the column's expand button
 * takes it to the whole tab and Esc brings it back. Outside any chat there is no column, and the
 * window-wide overlay is the fallback, drawing the same pane — the same rule files follow.
 */
import { Palette } from "lucide-react";
import { useCallback } from "react";

import { CanvasPane } from "@/components/canvas/canvas-pane";
import { useLayout } from "@/components/shell/layout/store";
import { useBoardOverlay } from "@/lib/design/board-overlay";
import { useColumnWiden } from "@/lib/column";
import { useCanvasHost, useCanvasPanel, type CanvasFocus, type CanvasRef } from "@/lib/design/canvas-panel";
import { useFileHost } from "@/lib/file-panel";

/** The chat a host key names: `chat:<id>` → `<id>`. */
function chatOf(host: string): string {
  return host.startsWith("chat:") ? host.slice("chat:".length) : "";
}

/**
 * Put `canvas` in the column of the chat tab `host`, bring the Canvas tab forward, and move his
 * view to `focus` once it is drawn.
 */
export function showCanvasIn(host: string, canvas: CanvasRef, full = false, focus?: CanvasFocus): void {
  const chat = chatOf(host);
  if (!chat) {
    // No chat, so no column: the window-wide overlay shows the same pane.
    useBoardOverlay.getState().show(canvas, focus);
    return;
  }
  useCanvasPanel.getState().show(host, canvas, focus);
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

/**
 * Where a canvas he shows goes. Beside the chat that asked, when that chat is on screen. When no
 * chat is open at all there is no column to put it in and nothing it could be popped over, so it
 * covers the window (the overlay). A conversation that is not on screen while others are gets
 * nothing: a canvas about a different chat, popped over the one you are in, is worse than none.
 */
export function openShownCanvas(
  request: { conversation: string; root: string; canvas: CanvasRef; full: boolean; focus?: CanvasFocus },
  chats: readonly string[],
  views: Record<string, { open: string[] } | undefined>,
): void {
  const host = hostForConversation(request.conversation, chats, views, request.root);
  if (host || chats.length === 0) showCanvasIn(host, request.canvas, request.full, request.focus);
}

/** How to open a canvas from here: in this chat's column, or over the window outside a chat. */
export function useShowCanvas(): (canvas: CanvasRef, full?: boolean, focus?: CanvasFocus) => void {
  const host = useFileHost()?.host ?? "";
  return useCallback(
    (canvas: CanvasRef, full?: boolean, focus?: CanvasFocus) => showCanvasIn(host, canvas, full, focus),
    [host],
  );
}

/** The Canvas tab's body: the canvas this chat last showed. */
export function CanvasPanel({ host }: { host: string }) {
  const { canvas } = useCanvasHost(host);

  if (!canvas) {
    return (
      <div className="text-muted-foreground flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
        <Palette className="size-5 opacity-60" aria-hidden />
        <p className="text-ui">Nothing on the canvas yet.</p>
        <p className="text-muted-foreground/75 text-ui-sm">Designs he shows you in this chat open here.</p>
      </div>
    );
  }
  return <CanvasPane host={host} />;
}
