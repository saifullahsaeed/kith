/**
 * A ⌘⏎ message survives the pane it was typed in going away.
 *
 * It was the one piece of unsent text nothing could see. ⌘⏎ empties the composer *before* handing
 * the words to `holdUntilIdle`, so while they wait they are not in the box, not in the drafts
 * store, and not in the transcript — they exist only in this module's `held`, and the thing they
 * are waiting for is a `deliver` closure over that pane's own `send`. Click another tab and the
 * pane is unmounted: the poll ran its twenty minutes and then delivered into a runtime nobody was
 * reading. Not sent, not shown, not held.
 *
 * `rescueHeld` is the way back out, and it is keyed on the conversation for the obvious reason —
 * with two chat panes open, the one being unmounted must not take the other's queued message with
 * it.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import { dropHeld, heldFiles, heldMessage, holdUntilIdle, isHolding, rescueHeld } from "./queued-send";

beforeEach(() => {
  dropHeld();
});

/** Put something in the hold without running the twenty-minute poll behind it.
 *
 *  `holdUntilIdle` starts by writing `held` and only then awaits, so calling it and never
 *  resolving the poll leaves exactly the state a queued message sits in. The fetch it polls with
 *  is stubbed to hang, which is what "a turn is still running" looks like from here. */
function queue(conversationId: string, text: string, deliver = vi.fn(), files: File[] = []) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => new Promise(() => {})),
  );
  // Deliberately not awaited: the point is the state *while* it waits.
  void import("./queued-send").then((module) =>
    module.holdUntilIdle(conversationId, text, deliver, files),
  );
  return deliver;
}

describe("a message waiting on the turn to finish", () => {
  it("comes back to the conversation it was typed in", async () => {
    queue("c-1", "when you're done, do the UI side");
    await vi.waitFor(() => expect(isHolding()).toBe(true));
    expect(rescueHeld("c-1")?.text).toBe("when you're done, do the UI side");
  });

  it("is not handed to a different conversation", async () => {
    queue("c-1", "meant for the first chat");
    await vi.waitFor(() => expect(isHolding()).toBe(true));
    // The case two panes make reachable: unmounting one must not empty the other's queue.
    expect(rescueHeld("c-2")).toBeNull();
    expect(heldMessage()).toBe("meant for the first chat");
  });

  it("stops waiting once it has been taken back", async () => {
    queue("c-1", "taken back");
    await vi.waitFor(() => expect(isHolding()).toBe(true));
    rescueHeld("c-1");
    // Or the composer goes on showing "Queued" for a message that is now an ordinary draft.
    expect(isHolding()).toBe(false);
    expect(heldMessage()).toBe("");
  });

  it("is nothing to rescue when nothing is waiting", () => {
    expect(rescueHeld("c-1")).toBeNull();
  });

  it("cannot be taken twice", async () => {
    queue("c-1", "only once");
    await vi.waitFor(() => expect(isHolding()).toBe(true));
    expect(rescueHeld("c-1")?.text).toBe("only once");
    expect(rescueHeld("c-1")).toBeNull();
  });

  it("keeps what was attached with it, and gives that back too", async () => {
    const shot = new File(["x"], "shot.png", { type: "image/png" });
    queue("c-1", "", vi.fn(), [shot]);
    await vi.waitFor(() => expect(isHolding()).toBe(true));
    expect(heldFiles()).toEqual([shot]);
    expect(rescueHeld("c-1")).toEqual({ text: "", files: [shot] });
  });
});

describe("when the turn ends", () => {
  it("sends the second of two ⌘⏎s, not neither", async () => {
    // Both waits end together. Matching on the words, the first one's wait took the slot the
    // second was in, saw different words, and dropped it.
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(null, { status: 204 })),
    );
    const first = vi.fn();
    const second = vi.fn();
    const shot = new File(["x"], "shot.png", { type: "image/png" });
    await Promise.all([holdUntilIdle("c-1", "first", first), holdUntilIdle("c-1", "", second, [shot])]);
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledWith("", [shot]);
    expect(isHolding()).toBe(false);
  });
});
