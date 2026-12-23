import { NoVoice, speech } from "@/lib/backend/voice";

import { SYSTEM_VOICE } from "./prefs";
import { spokenPieces } from "./speakable";

/**
 * His voice: text in, sound out, and a way to stop it mid-word.
 *
 * The sound is made on the server — it holds the OpenRouter key — a piece at a time, each fetched
 * while the one before it plays, so the first words start after one short request rather than
 * after the whole reply has been rendered.
 *
 * Played through an `AudioContext`, not an `<audio>` element, for two reasons that are both about
 * this app. The page's policy allows media from its own origin only, and a fetched sentence is a
 * `blob:`; and sound that leaves through the page's own audio path is what the microphone's echo
 * canceller is given to subtract, which is the difference between being able to talk over him
 * and him hearing himself.
 *
 * **When the server cannot speak** — no OpenRouter key, an older server without the route, the
 * network down — the Mac's own voice says it instead. A call that goes silent because a sentence
 * could not be bought is worse than one that changes voice.
 */

let player: AudioContext | null = null;
/** Set when the server said it has no voice to give, so the next reply does not ask again. */
let serverSilent = false;

/** Ask the server again next time. Whether it has a voice is a setting, and can have changed. */
export function retryServerVoice(): void {
  serverSilent = false;
}

function context(): AudioContext {
  player ??= new AudioContext();
  if (player.state === "suspended") void player.resume().catch(() => {});
  return player;
}

/** Say `text`. Resolves when it has all been said, or when `signal` stops it. Never rejects:
 *  a reply that could not be spoken is still on screen. */
export async function say(text: string, voice: string, signal: AbortSignal): Promise<void> {
  const pieces = spokenPieces(text);
  if (pieces.length === 0 || signal.aborted) return;
  if (voice === SYSTEM_VOICE || serverSilent) return saySystem(pieces, signal);

  /** Each piece is asked for one ahead of the one playing. */
  const fetched = new Map<number, Promise<AudioBuffer>>();
  const fetchPiece = (index: number): Promise<AudioBuffer> => {
    let pending = fetched.get(index);
    if (!pending) {
      pending = speech(pieces[index] ?? "", voice, signal).then((bytes) => context().decodeAudioData(bytes));
      // Looked at when it is this piece's turn; until then a failure is not anyone's yet.
      pending.catch(() => {});
      fetched.set(index, pending);
    }
    return pending;
  };

  for (let index = 0; index < pieces.length; index++) {
    if (signal.aborted) return;
    let buffer: AudioBuffer;
    try {
      buffer = await fetchPiece(index);
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof NoVoice) serverSilent = true;
      // What is left, in the voice that needs nobody.
      return saySystem(pieces.slice(index), signal);
    }
    if (index + 1 < pieces.length) void fetchPiece(index + 1);
    await play(buffer, signal);
  }
}

function play(buffer: AudioBuffer, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const source = context().createBufferSource();
    source.buffer = buffer;
    source.connect(context().destination);
    const stop = () => {
      try {
        source.stop();
      } catch {
        // Already ended.
      }
    };
    source.onended = () => {
      signal.removeEventListener("abort", stop);
      resolve();
    };
    signal.addEventListener("abort", stop, { once: true });
    source.start();
  });
}

function saySystem(pieces: readonly string[], signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const synth = typeof window !== "undefined" ? window.speechSynthesis : undefined;
    if (!synth || typeof SpeechSynthesisUtterance === "undefined" || signal.aborted) return resolve();
    let left = pieces.length;
    const done = () => {
      signal.removeEventListener("abort", stop);
      resolve();
    };
    const stop = () => {
      synth.cancel();
      done();
    };
    signal.addEventListener("abort", stop, { once: true });
    // A piece at a time: Chromium cuts one long utterance off after about fifteen seconds.
    for (const piece of pieces) {
      const utterance = new SpeechSynthesisUtterance(piece);
      utterance.onend = utterance.onerror = () => {
        left -= 1;
        if (left <= 0 && !signal.aborted) done();
      };
      synth.speak(utterance);
    }
  });
}
