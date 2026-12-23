import { useSyncExternalStore } from "react";

import { voices, type Voices } from "@/lib/backend/voice";

/**
 * What the server can do with a voice right now: hear, speak, place a call — and, when it
 * cannot, whether that is because it was turned off.
 *
 * Asked once for the window and again whenever the voice models are saved, because those are
 * settings now and "off" has to be real: someone who blanked the speech-to-text model does not
 * want a mic button that answers with an error, they want no mic button.
 *
 * **Turned off is not the same as not connected.** Without an OpenRouter key the buttons stay,
 * because pressing one is how a person finds out what voice needs. With the model blanked there
 * is nothing to find out — it was their choice — so the buttons go.
 */
let current: Voices | null = null;
let asking = false;
const changed = new Set<() => void>();

export function refreshVoiceServed(): void {
  if (asking) return;
  asking = true;
  void voices()
    .then((found) => {
      current = found;
      for (const notify of changed) notify();
    })
    .finally(() => {
      asking = false;
    });
}

export function voiceServed(): Voices | null {
  return current;
}

export function subscribeVoiceServed(notify: () => void): () => void {
  changed.add(notify);
  if (!current) refreshVoiceServed();
  return () => changed.delete(notify);
}

/**
 * The server has said there is no call to place — not connected, or the call model left blank —
 * so voice mode can start on the slower way at once instead of after a refusal.
 *
 * Only on its word. An answer that could not be fetched also reads `line: false`, and so does
 * one from before a key was added on another page; neither may quietly cost him the call, so
 * without the server's own account of its models the call is simply tried.
 */
export function noCallOffered(): boolean {
  return Boolean(current?.models) && current?.line === false;
}

/** Voice input was turned off in the settings: no mic, no talk key, no voice mode. */
export function voiceInputOff(): boolean {
  return current?.models?.hear === "";
}

export function useVoiceServed(): Voices | null {
  return useSyncExternalStore(subscribeVoiceServed, voiceServed, () => null);
}

export function useVoiceInputOff(): boolean {
  return useSyncExternalStore(subscribeVoiceServed, voiceInputOff, () => false);
}

/** Said where a press would otherwise have opened the microphone. */
export const VOICE_INPUT_OFF = "Voice input is turned off. Settings, Conversation, Voice models turns it back on.";

/** For tests. */
export function setVoiceServedForTest(served: Voices | null): void {
  current = served;
  for (const notify of changed) notify();
}
