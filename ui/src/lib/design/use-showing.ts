/**
 * When he puts something in front of you, open it — beside the chat that asked.
 *
 * The other half of `canvas` open and focus (and of every old show call, which now runs as a
 * temporary canvas: `design` show, `show_canvas`, `show_board`). He could make
 * designs and never show one — asked to, he went looking for the word "board" with `find`,
 * `git log` and two plugin reads, because the surface that draws them belongs to the interface
 * and nothing told him it could be opened.
 *
 * The event carries no payload (`kernel/changes` never does), so this is the refetch that
 * follows the ping: ask what he is showing, hand it to `open`, and take it. Taken immediately,
 * because the state means "he just asked" and not "this is on screen" — leaving it set would
 * reopen the board every time the app relaunched.
 *
 * `open` decides where. It used to open over the whole window whichever chat asked; now the
 * shell finds the tab holding that conversation (or showing it, or its root chat, for an agent) and
 * puts the board in its column. A conversation that is not on screen gets nothing popped over the
 * one you are in — the canvas strip under his reply is still there to open it from.
 */
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { fetchShowing, takeShowing } from "@/lib/backend/brain";
import { adhocOf, type CanvasFocus, type CanvasRef } from "@/lib/design/canvas-panel";
import { keys } from "@/lib/query-keys";

export type ShowRequest = {
  /** The conversation whose turn asked. */
  conversation: string;
  /** The chat at the top of its agent tree — where an agent's canvas goes when its view is shut. */
  root: string;
  canvas: CanvasRef;
  /** He asked for the whole tab rather than the column. */
  full: boolean;
  /** Where his view goes once it is drawn: a page, or one artboard (and Play). */
  focus?: CanvasFocus;
};

type Shown = NonNullable<Awaited<ReturnType<typeof fetchShowing>>>;

/** A temporary view's name, as `canvas_frames._ADHOC` writes it. A saved canvas titled "Adhoc
 *  ideas" is `adhoc-ideas`, which is not one. */
const ADHOC = /^adhoc-[0-9a-f]{16}$/;

/** What a showing opens: a saved canvas, or a temporary view of the pages it lists. A `board`
 *  (before canvases were folders) is a temporary view of its designs, as it always opened. */
function canvasOf(data: Shown): CanvasRef | null {
  if (!data.board) return null;
  const designs = Array.isArray(data.designs) ? data.designs : [];
  const temporary = { board: data.board, projectId: data.projectId ?? null, title: data.note || undefined, designs };
  if (data.kind === "board") return adhocOf(temporary);
  if (data.kind !== "canvas") return null;
  return ADHOC.test(data.board) && designs.length ? adhocOf(temporary) : { slug: data.board };
}

/** `{page}` or `{file, play?}`, as `canvas` open and focus send it; anything else is no focus. */
function focusOf(value: unknown): CanvasFocus | undefined {
  if (!value || typeof value !== "object") return undefined;
  const one = value as Record<string, unknown>;
  if (typeof one.file === "string" && one.file) return one.play === true ? { file: one.file, play: true } : { file: one.file };
  if (typeof one.page === "string" && one.page) return { page: one.page };
  return undefined;
}

export function useShowing(open: (request: ShowRequest) => void): void {
  const cache = useQueryClient();

  const { data } = useQuery({
    queryKey: keys.showing(),
    queryFn: fetchShowing,
    // Only ever refetched by a `showing` change — polling for this would be a timer, and the
    // whole point of the event stream is that nothing owns one.
    staleTime: Infinity,
  });

  useEffect(() => {
    const canvas = data ? canvasOf(data) : null;
    if (!data || !canvas) return;
    const focus = focusOf(data.focus);
    open({
      conversation: data.conversation ?? "",
      root: data.root ?? data.conversation ?? "",
      full: data.full === true,
      canvas,
      ...(focus ? { focus } : {}),
    });
    void takeShowing().then(() => cache.setQueryData(keys.showing(), null));
  }, [data, open, cache]);
}
