import { create } from "zustand";

import type { WindowAction } from "./commands";

/**
 * Whether voice mode is on in this window, and which chat has the call.
 *
 * One microphone, so one call. **It belongs to the chat it was started in, for as long as that
 * chat is on screen** — looking at the board, or clicking into another pane, does not take it
 * away: a call that hung up because you glanced at something else would be the opposite of
 * hands-free. It moves only when its chat goes away — you switched that tab, or said "new chat" —
 * and then the chat that is in front takes it over. If nothing does within a moment (you closed
 * the last chat, or went to Settings), the mode turns itself off, so it is never "on" with nobody
 * listening.
 *
 * Not saved. A window that reopened with the microphone already live would be listening before
 * you had asked it anything.
 */
type Mode = {
  on: boolean;
  /** The composer whose chat has the call. Null for the moment between two chats. */
  owner: object | null;
  /** The chat the call was just taken from, which must not take it straight back. */
  leaving: object | null;
  /** Whether that chat is still on screen — it handed the call on ("new chat") rather than
   *  going away — so the call can return to it if no other chat turns up to take it. */
  leavingStays: boolean;
};

const mode = create<Mode>(() => ({ on: false, owner: null, leaving: null, leavingStays: false }));

/** How long the mode waits for another chat to take the call before giving up. */
export const HANDOVER_MS = 1500;
let handover: ReturnType<typeof setTimeout> | null = null;

function awaitTaker(): void {
  if (handover) clearTimeout(handover);
  handover = setTimeout(() => {
    handover = null;
    const now = mode.getState();
    if (!now.on || now.owner !== null) return;
    // Nobody took it. A chat that only offered it — "new chat" said in a chat that already is
    // one — has it back; one that went away leaves the mode with nowhere to be, so it ends.
    if (now.leaving && now.leavingStays) mode.setState({ owner: now.leaving, leaving: null, leavingStays: false });
    else mode.setState({ on: false, leaving: null, leavingStays: false });
  }, HANDOVER_MS);
}

export function useVoiceMode(): boolean {
  return mode((state) => state.on);
}

export function voiceModeOn(): boolean {
  return mode.getState().on;
}

/** Whether this composer's chat has the call. */
export function useOwnsVoice(composer: object): boolean {
  return mode((state) => state.on && state.owner === composer);
}

/** Whether the call is looking for a chat, and this one may take it. */
export function useVoiceUnclaimed(composer: object): boolean {
  return mode((state) => state.on && state.owner === null && state.leaving !== composer);
}

/** Whether a call is on somewhere in this window right now. */
export function voiceCallOn(): boolean {
  const now = mode.getState();
  return now.on && now.owner !== null;
}

/** Turn the mode on — for `owner`'s chat, or for whichever chat is in front when none is named —
 *  or off. */
export function setVoiceMode(on: boolean, owner: object | null = null): void {
  if (!on) {
    if (handover) clearTimeout(handover);
    handover = null;
    mode.setState({ on: false, owner: null, leaving: null, leavingStays: false });
    return;
  }
  if (mode.getState().on) return;
  mode.setState({ on: true, owner, leaving: null, leavingStays: false });
  if (!owner) awaitTaker();
}

/** The chat in front takes a call nobody has. */
export function claimVoice(composer: object): void {
  const now = mode.getState();
  if (!now.on || now.owner !== null || now.leaving === composer) return;
  if (handover) clearTimeout(handover);
  handover = null;
  mode.setState({ owner: composer, leaving: null, leavingStays: false });
}

/** This chat is going away: the next one in front has the call. */
export function releaseVoice(composer: object): void {
  const now = mode.getState();
  if (!now.on) return;
  // Already offered on, and now gone as well: there is no coming back to it.
  if (now.owner === null && now.leaving === composer) mode.setState({ leavingStays: false });
  if (now.owner !== composer) return;
  mode.setState({ owner: null, leaving: composer, leavingStays: false });
  awaitTaker();
}

/** This chat offers the call on — "new chat" — and keeps it if no other chat appears. */
export function offerVoice(composer: object): void {
  const now = mode.getState();
  if (!now.on || now.owner !== composer) return;
  mode.setState({ owner: null, leaving: composer, leavingStays: true });
  awaitTaker();
}

/**
 * What the window can do when told to out loud — a new chat, the next tab.
 *
 * A chat's composer hears the words, and none of these are a chat's to do: they belong to the
 * workspace above every pane. So the workspace says here what it can do, and the composer asks.
 */
const actions = new Map<WindowAction, () => void>();

export function provideWindowAction(action: WindowAction, run: () => void): () => void {
  actions.set(action, run);
  return () => {
    if (actions.get(action) === run) actions.delete(action);
  };
}

/** Do it. False when nothing in this window offers it — a chat open on its own in a browser tab. */
export function windowAction(action: WindowAction): boolean {
  const run = actions.get(action);
  if (!run) return false;
  run();
  return true;
}

/**
 * The next message this window sends was said aloud.
 *
 * A call sends through the thread's runtime like any other message, and the request is built a
 * layer down, in the adapter, which has no way to know how the words arrived. So the call says
 * so here a moment before it sends, and the adapter takes the note when it builds the request —
 * once, and only if it is fresh, so a send that never happened cannot mark the next typed one.
 */
let spokenAt = 0;
const FRESH_MS = 5000;

export function markSpoken(): void {
  spokenAt = Date.now();
}

export function takeSpoken(): boolean {
  const fresh = spokenAt !== 0 && Date.now() - spokenAt < FRESH_MS;
  spokenAt = 0;
  return fresh;
}
