/**
 * When he puts something in front of you, open it — beside the chat that asked.
 *
 * The other half of `design` show (once `show_canvas`, before that `show_board`). He could make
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
import type { OpenBoard } from "@/lib/design/board-overlay";
import { keys } from "@/lib/query-keys";

export type ShowRequest = {
  /** The conversation whose turn asked. */
  conversation: string;
  /** The chat at the top of its agent tree — where an agent's board goes when its view is shut. */
  root: string;
  board: OpenBoard;
  /** He asked for the whole tab rather than the column. */
  full: boolean;
};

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
    if (!data || data.kind !== "board" || !data.board) return;
    open({
      conversation: data.conversation ?? "",
      root: data.root ?? data.conversation ?? "",
      full: data.full === true,
      board: {
        board: data.board,
        projectId: data.projectId ?? null,
        title: data.note || undefined,
        designs: Array.isArray(data.designs) ? data.designs : [],
      },
    });
    void takeShowing().then(() => cache.setQueryData(keys.showing(), null));
  }, [data, open, cache]);
}
