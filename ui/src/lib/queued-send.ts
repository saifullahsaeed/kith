/**
 * ⌘⏎ — say it after he finishes, not to the turn he is in.
 *
 * Enter, while he is working, steers: the text lands in the running turn at its next round and
 * changes what it does. That is the right default, because the thing people type mid-turn is
 * usually a correction.
 *
 * It is not always. "When you're done, also do the UI side" is a queue, not a correction — and
 * steering it would make him abandon what he is doing to start the next thing. So ⌘⏎ holds the
 * message until the turn is over and then sends it as an ordinary one.
 *
 * **It genuinely waits.** Posting immediately would start a second turn beside the first, which
 * is a real hazard rather than a tidiness point: two turns in one conversation share a stop
 * switch and a live-turn slot, and the loser of that race is a run nobody can stop. So this
 * polls until the conversation is quiet, then lets the normal send proceed.
 *
 * **Which conversation is not kept here any more.** This module held a `readConversation` getter
 * that every adapter overwrote as its pane mounted, so with several chats open the answer was
 * whichever one had mounted last — and a steer could be delivered into a conversation other than
 * the one being typed in. The composer reads `useConversationId()` instead: one value per subtree,
 * and a subtree is a conversation. What stays here is what is genuinely about the *process* — one
 * held message, waiting.
 */

import { streamFetch } from "@/lib/backend/transport";

/**
 * Whether a ⌘⏎ message is sitting here waiting for the turn to end, and who to tell.
 *
 * The wait happens in `holdUntilIdle`, which the composer calls directly — so for up to twenty
 * minutes nothing has been sent, and without saying so that is indistinguishable from a message
 * that was sent and got no reply, which is the one reading it must not have.
 *
 * It went through the adapter once, behind a flag the composer set on ⌘⏎ and the adapter read
 * before its fetch. That flag outlived its own mechanism: `queueNextSend` lost its last caller
 * when the composer started calling `holdUntilIdle` itself, so the adapter went on asking a
 * question whose answer could no longer be yes. Three comments still described it as the live
 * path.
 *
 * Published here rather than returned, because the composer that needs to say "waiting" and the
 * adapter that is doing the waiting are separated by the assistant-ui runtime and cannot reach
 * each other any other way.
 */
let holding = false;
const listeners = new Set<() => void>();

function setHolding(value: boolean): void {
  if (holding === value) return;
  holding = value;
  for (const notify of listeners) notify();
}

/** For `useSyncExternalStore` in the composer. */
export function subscribeHolding(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

export function isHolding(): boolean {
  return holding;
}

/**
 * A ⌘⏎ message, held here until the turn is over, then sent.
 *
 * **The flag-and-wait version did not work, and could not have.** It set a flag and then called
 * the runtime's `send`, whose first line is `abortController.abort()` — so the turn it was
 * meant to wait behind was killed by the very act of queueing behind it. The wait then asked
 * whether anything was running, was told no (correctly — it had just been stopped), and sent
 * immediately. ⌘⏎ was a Stop with extra steps. The adapter's own comment says the abort
 * happens before it gets there; the conclusion drawn from it was the wrong one.
 *
 * So the wait happens *before* the runtime is touched, in the keystroke, exactly as steering
 * does and for exactly the same reason: anything that reaches `performRoundtrip` has already
 * aborted the run in flight, so nothing that wants the run to survive may go through it.
 */
interface Held {
  text: string;
  /** What was attached when ⌘⏎ was pressed. Held with the words rather than left in the box, or
   *  the box would show them as part of the *next* message — and an Enter typed meanwhile would
   *  steer them into this turn instead. */
  files: readonly File[];
  /** Which chat it is waiting in. Carried so that a pane going away can tell whether the thing
   *  waiting is *its* — see `rescueHeld`. */
  conversationId: string;
  deliver: (text: string, files: readonly File[]) => void;
}
let held: Held | null = null;

const NONE: readonly File[] = [];

/** What is waiting, for the composer to show. Empty when nothing is. */
export function heldMessage(): string {
  return held?.text ?? "";
}

/** What is attached to it — the same array while it waits, for `useSyncExternalStore`. */
export function heldFiles(): readonly File[] {
  return held?.files ?? NONE;
}

/**
 * Take back what is waiting for this conversation, and stop waiting.
 *
 * Called when the pane holding it is about to stop existing, which is a case this module could
 * not survive: `deliver` closes over that composer's own `setText` and `send`, so once the pane is
 * unmounted the poll goes on running for up to twenty minutes and then hands the message to a
 * runtime nobody is reading. It was sent nowhere, shown nowhere, and — because ⌘⏎ empties the box
 * before it gets here — held nowhere either. The words simply stopped existing.
 *
 * So the pane takes them back on the way out and puts them where unsent text goes; see
 * `KeepTheDraft`. Returns null when nothing is waiting, or when what is waiting belongs to a
 * different chat.
 */
export function rescueHeld(conversationId: string): { text: string; files: readonly File[] } | null {
  if (!held || held.conversationId !== conversationId) return null;
  const { text, files } = held;
  dropHeld();
  return { text, files };
}

/**
 * Hold `text` until the conversation is quiet, then hand it back to `deliver` to send.
 *
 * `deliver` puts the words back in the composer and sends them — by then there is genuinely no
 * turn to abort, which is the condition the old code assumed rather than established.
 */
export async function holdUntilIdle(
  conversationId: string,
  text: string,
  deliver: (text: string, files: readonly File[]) => void,
  files: readonly File[] = [],
): Promise<void> {
  // One at a time: a second ⌘⏎ replaces the first rather than queueing two turns behind each
  // other, which is a shape nobody asked for and every caller would have to reason about.
  const mine: Held = { text, files, conversationId, deliver };
  held = mine;
  setHolding(true);
  let still = false;
  try {
    await pollUntilIdle(conversationId);
  } finally {
    // Which one is waiting, by identity, not by its words. Matching on text both lost the second
    // of two ⌘⏎s — the first one's wait ended, took the slot the second was in, saw different
    // words and dropped it — and could not tell two picture-only messages apart at all.
    still = held === mine;
    if (still) {
      held = null;
      setHolding(false);
    }
  }
  // Dropped if something else claimed the slot while this was waiting — that message is the
  // one the person meant, and sending both would be two turns from one intent.
  if (still) mine.deliver(mine.text, mine.files);
}

/** Give up on whatever is waiting. */
export function dropHeld(): void {
  held = null;
  setHolding(false);
}

/** How often to ask whether the turn has ended. Two seconds is under the round time of
 *  anything real, so the wait ends within a round of the turn actually finishing, and it is
 *  slow enough that a ten-minute turn costs a few hundred cheap requests rather than thousands. */
const POLL_MS = 2000;

/** Give up waiting after this long and send anyway. A turn that has run for twenty minutes is
 *  one the person is watching; holding their message hostage to it indefinitely is worse than
 *  sending it into a conversation that is still busy. */
const GIVE_UP_MS = 20 * 60 * 1000;

/* `waitUntilIdle` was here — the same body as `holdUntilIdle` without the held text. Its only
 * caller was the adapter branch behind the dead `queuedNext` flag, so removing that left it
 * unreachable. `pollUntilIdle` below is the part both of them were really made of. */

async function pollUntilIdle(conversationId: string): Promise<void> {
  const until = Date.now() + GIVE_UP_MS;
  while (Date.now() < until) {
    try {
      const response = await streamFetch(`/api/chat/${conversationId}/attach`, { method: "GET" });
      // 204 is "nothing running". Anything else — a stream, or an error we cannot read — means
      // carry on waiting, except that an error should not wait forever, hence the deadline.
      if (response.status === 204) {
        void response.body?.cancel();
        return;
      }
      void response.body?.cancel();
    } catch {
      // The server being briefly unreachable is not a reason to drop someone's message.
    }
    await new Promise((wake) => setTimeout(wake, POLL_MS));
  }
}
