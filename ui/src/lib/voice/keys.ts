import { activeComposer } from "@/lib/active-composer";

import { voiceCallOn } from "./mode";
import { voiceInputOff } from "./served";
import type { Talk } from "./talk";

/**
 * The talk key: hold **right ⌥**, unless you chose another.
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
 * The keys that can be the talk key — a short list rather than "press any key".
 *
 * Everything above depends on the key being a bare modifier: it types nothing while held, and
 * anything pressed with it is a chord that cancels the recording. A letter, a function key that
 * macOS has already taken for brightness, or a combination that has to be released in the right
 * order would each need rules of their own, so the choice is among the keys the rules already
 * hold for. Right ⌥ was the only one, and not every keyboard has it — or has it somewhere a
 * thumb can rest.
 */
export const TALK_KEYS = [
  { code: "AltRight", label: "right ⌥", name: "Right ⌥" },
  { code: "MetaRight", label: "right ⌘", name: "Right ⌘" },
  { code: "ControlRight", label: "right ⌃", name: "Right ⌃" },
  { code: "AltLeft", label: "left ⌥", name: "Left ⌥" },
  { code: "ControlLeft", label: "left ⌃", name: "Left ⌃" },
] as const;

/** No key at all: the mic button is the only way to talk. */
export const NO_TALK_KEY = "";

const STORED_AS = "kith.talk-key";
const changed = new Set<() => void>();

function stored(): string {
  try {
    const saved = localStorage.getItem(STORED_AS);
    if (saved === NO_TALK_KEY || TALK_KEYS.some((one) => one.code === saved)) return saved as string;
  } catch {
    // No storage (a locked-down frame, a test without one) is the default key, not a crash.
  }
  return TALK_KEY;
}

let chosen: string | null = null;

/** The `code` of the key that talks now, or "" when it is switched off. */
export function talkKey(): string {
  chosen ??= stored();
  return chosen;
}

/** Choose the talk key, for this window and the next launch. Anything not on the list is the default. */
export function setTalkKey(code: string): void {
  chosen = code === NO_TALK_KEY || TALK_KEYS.some((one) => one.code === code) ? code : TALK_KEY;
  try {
    localStorage.setItem(STORED_AS, chosen);
  } catch {
    // Kept for this window at least.
  }
  for (const notify of changed) notify();
}

/** For `useSyncExternalStore`: the hints name the key, so they follow it. */
export function subscribeTalkKey(notify: () => void): () => void {
  changed.add(notify);
  return () => changed.delete(notify);
}

/** How the hints write the key — "right ⌥" — or "" when there is none to name. */
export function talkKeyLabel(code: string = talkKey()): string {
  return TALK_KEYS.find((one) => one.code === code)?.label ?? "";
}

type Modifier = "metaKey" | "ctrlKey" | "shiftKey" | "altKey";
const MODIFIERS: readonly Modifier[] = ["metaKey", "ctrlKey", "shiftKey", "altKey"];

/** The flag a talk key sets by being pressed, which is not a reason to ignore it. */
function ownModifier(code: string): Modifier | null {
  if (code.startsWith("Meta")) return "metaKey";
  if (code.startsWith("Control")) return "ctrlKey";
  if (code.startsWith("Alt")) return "altKey";
  return null;
}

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
  // In voice mode the microphone is already open and the box is not there to put words in:
  // the talk key has nothing to do until the mode is off again.
  if (voiceCallOn()) return null;
  // Turned off in the settings: the key is an ordinary key again.
  if (voiceInputOff()) return null;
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
export function talkKeys(
  resolve: () => Talk | null,
  busy: () => Talk | null,
  all: () => Iterable<Talk>,
  /** Read at each press, so changing the key in Settings takes effect without a reload. */
  key: () => string = talkKey,
) {
  let held: Talk | null = null;
  /** The key that started the hold — its release ends it, even if the setting changed meanwhile. */
  let heldBy = "";
  return {
    keydown(
      event: Pick<KeyboardEvent, "code" | "key" | "repeat" | "metaKey" | "ctrlKey" | "shiftKey" | "isComposing" | "preventDefault" | "stopPropagation"> & {
        altKey?: boolean;
      },
    ) {
      const talkCode = key();
      if (talkCode && event.code === talkCode) {
        if (event.repeat || event.isComposing) return;
        if (held) {
          // A fresh press while one is still held means its release never arrived (dropped by
          // the OS mid-hold). Holding on to it would refuse every press from now on.
          held.interrupt();
          held = null;
        }
        // Part of a chord already — but not on account of the modifier this key is.
        const own = ownModifier(talkCode);
        if (MODIFIERS.some((one) => one !== own && event[one])) return;
        const talk = resolve();
        if (!talk) return;
        held = talk;
        heldBy = talkCode;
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
      if (!held || event.code !== heldBy) return;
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
