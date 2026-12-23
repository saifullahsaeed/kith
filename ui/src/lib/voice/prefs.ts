/**
 * How voice mode behaves, as you chose it — kept in this window like the talk key, and for the
 * same reason: it is about these speakers and this microphone, not about him.
 *
 * Whether voice mode is *on* is deliberately not here. A choice that persisted would open the
 * microphone at launch, before you had asked for anything.
 */

import { END_MS } from "./vad";

/** `system` is the Mac's own voice: free, instant, offline, and plainly a machine. */
export const SYSTEM_VOICE = "system";

export type Pause = "short" | "normal" | "long";

/** How long a pause ends what you were saying. */
export const PAUSES: Record<Pause, { ms: number; name: string }> = {
  short: { ms: 600, name: "Short" },
  normal: { ms: END_MS, name: "Normal" },
  long: { ms: 1500, name: "Long" },
};

export interface VoicePrefs {
  /** Read his replies out. Off, voice mode is hands-free input and you read the answers. */
  speak: boolean;
  /** One of the server's voices, `SYSTEM_VOICE`, or "" for the server's default. */
  voice: string;
  pause: Pause;
  /** Keep listening while he speaks, so talking over him stops him. On: it is half of what
   *  makes a call a call, and the browser cancels his voice out of the microphone. Off is for a
   *  room where that fails and he keeps stopping himself — the mic is then shut while he speaks. */
  interrupt: boolean;
}

const DEFAULTS: VoicePrefs = { speak: true, voice: "", pause: "normal", interrupt: true };
const STORED_AS = "kith.voice";
const changed = new Set<() => void>();
let current: VoicePrefs | null = null;

function stored(): VoicePrefs {
  try {
    const saved = JSON.parse(localStorage.getItem(STORED_AS) ?? "null") as Partial<VoicePrefs> | null;
    if (saved && typeof saved === "object") {
      return {
        speak: typeof saved.speak === "boolean" ? saved.speak : DEFAULTS.speak,
        voice: typeof saved.voice === "string" ? saved.voice : DEFAULTS.voice,
        pause: saved.pause && saved.pause in PAUSES ? saved.pause : DEFAULTS.pause,
        interrupt: typeof saved.interrupt === "boolean" ? saved.interrupt : DEFAULTS.interrupt,
      };
    }
  } catch {
    // No storage, or something else's JSON under the name: the defaults, not a crash.
  }
  return DEFAULTS;
}

export function voicePrefs(): VoicePrefs {
  current ??= stored();
  return current;
}

export function setVoicePrefs(change: Partial<VoicePrefs>): void {
  current = { ...voicePrefs(), ...change };
  try {
    localStorage.setItem(STORED_AS, JSON.stringify(current));
  } catch {
    // Kept for this window at least.
  }
  for (const notify of changed) notify();
}

/** For `useSyncExternalStore`. */
export function subscribeVoicePrefs(notify: () => void): () => void {
  changed.add(notify);
  return () => changed.delete(notify);
}
