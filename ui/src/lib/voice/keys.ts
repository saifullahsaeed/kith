import { activeComposer } from "@/lib/active-composer";

import type { Talk } from "./talk";

/**
 * The talk key: hold **right ⌥**.
 *
 * A modifier on its own types nothing, so holding it can never leave a stray character in the
 * box, and the right-hand one is the one nothing in this app binds — every chord in
 * `shell/layout/keys.ts` is ⌘-led, and ⌥ shortcuts are typed with the left hand. A key pressed
 * while it is held turns the hold into a chord (⌥→ to jump a word), and the recording is
 * dropped without a word, so the key keeps its ordinary meaning everywhere it had one.
 *
 * `code`, not `key`: `key` is "Alt" for both sides.
 */
export const TALK_KEY = "AltRight";

/**
 * Which chat's composer a press belongs to: the focused chat's, as `lib/active-composer` already
 * publishes it for dropped files — the same answer to the same question. Settled at keydown and
 * held through the release, so focus moving mid-sentence cannot send the words somewhere else.
 */
const talks = new Map<object, Talk>();

export function registerTalk(owner: object, talk: Talk): () => void {
  talks.set(owner, talk);
  install();
  return () => {
    if (talks.get(owner) === talk) talks.delete(owner);
    keys.forget(talk);
  };
}

function inFront(): Talk | null {
  const composer = activeComposer();
  return (composer && talks.get(composer)) ?? null;
}

function anyBusy(): Talk | null {
  const front = inFront();
  if (front?.isBusy()) return front;
  for (const talk of talks.values()) if (talk.isBusy()) return talk;
  return null;
}

/** The decisions, apart from the listeners, so a test can drive them with plain events. */
export function talkKeys(resolve: () => Talk | null, busy: () => Talk | null, all: () => Iterable<Talk>) {
  let held: Talk | null = null;
  return {
    keydown(event: Pick<KeyboardEvent, "code" | "key" | "repeat" | "metaKey" | "ctrlKey" | "shiftKey" | "isComposing" | "preventDefault" | "stopPropagation">) {
      if (event.code === TALK_KEY) {
        if (event.repeat || event.isComposing) return;
        if (held) {
          // A fresh press while one is still held means its release never arrived (dropped by
          // the OS mid-hold). Holding on to it would refuse every press from now on.
          held.interrupt();
          held = null;
        }
        if (event.metaKey || event.ctrlKey || event.shiftKey) return;
        const talk = resolve();
        if (!talk) return;
        held = talk;
        talk.press("key");
        return;
      }
      if (event.key === "Escape") {
        const talk = held ?? busy();
        held = null;
        if (talk?.escape()) {
          // Taken before the composer sees it: Esc there stops the turn, and cancelling a
          // recording must not also end the work he is doing.
          event.preventDefault();
          event.stopPropagation();
        }
        return;
      }
      if (held) {
        held.interrupt();
        held = null;
      }
    },
    keyup(event: Pick<KeyboardEvent, "code">) {
      if (event.code !== TALK_KEY || !held) return;
      const talk = held;
      held = null;
      talk.release("key");
    },
    blur() {
      held = null;
      for (const talk of all()) talk.blur();
    },
    forget(talk: Talk) {
      if (held === talk) held = null;
    },
  };
}

const keys = talkKeys(inFront, anyBusy, () => talks.values());
let installed = false;

/** Once per window, and capture-phase, so the talk key is seen before any handler below can
 *  swallow it — and Esc is decided here before the composer's own Esc stops a turn. */
function install(): void {
  if (installed || typeof window === "undefined") return;
  installed = true;
  window.addEventListener("keydown", (event) => keys.keydown(event), { capture: true });
  window.addEventListener("keyup", (event) => keys.keyup(event), { capture: true });
  window.addEventListener("blur", () => keys.blur());
}
