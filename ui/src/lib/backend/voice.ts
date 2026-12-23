/**
 * Voice's server calls: a recording in and the words out, and his words in and the sound out.
 *
 * The audio goes to Kith's own server and that server calls OpenRouter, because the key lives
 * there and never comes to this window. `conversation` lets the server pass the chat's project,
 * files and identifiers to the speech model as hints.
 */

export type Heard = { text: string; model: string; ms: number };

export async function transcribe(audio: Blob, conversationId: string, signal?: AbortSignal): Promise<Heard> {
  const query = conversationId ? `?conversation=${encodeURIComponent(conversationId)}` : "";
  const init: RequestInit = {
    method: "POST",
    body: audio,
    headers: { "Content-Type": audio.type || "audio/wav" },
  };
  if (signal) init.signal = signal;
  const response = await fetch(`/api/voice/transcribe${query}`, init);
  const body = (await response.json().catch(() => ({}))) as { text?: unknown; model?: unknown; ms?: unknown; error?: unknown };
  if (!response.ok) {
    throw new Error(typeof body.error === "string" && body.error ? body.error : `Couldn't transcribe that (${response.status}).`);
  }
  return {
    text: typeof body.text === "string" ? body.text : "",
    model: typeof body.model === "string" ? body.model : "",
    ms: typeof body.ms === "number" ? body.ms : 0,
  };
}

/** The server has no voice to give at all — no OpenRouter connection, or a server from before it
 *  could speak — as opposed to failing to give one this time. */
export class NoVoice extends Error {}

/** `text` as sound, in one of the server's voices ("" for its default). */
export async function speech(text: string, voice: string, signal?: AbortSignal): Promise<ArrayBuffer> {
  const init: RequestInit = {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, ...(voice ? { voice } : {}) }),
  };
  if (signal) init.signal = signal;
  const response = await fetch("/api/voice/speak", init);
  if (response.status === 404 || response.status === 405 || response.status === 409) throw new NoVoice();
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { error?: unknown };
    throw new Error(typeof body.error === "string" && body.error ? body.error : `Couldn't speak that (${response.status}).`);
  }
  return response.arrayBuffer();
}

export type Voices = { available: boolean; voices: string[]; default: string };

/** The voices on offer. `available: false` (and on any failure) means only the system's own. */
export async function voices(): Promise<Voices> {
  try {
    const response = await fetch("/api/voice/voices");
    if (!response.ok) return { available: false, voices: [], default: "" };
    const body = (await response.json()) as Partial<Voices>;
    return {
      available: Boolean(body.available),
      voices: Array.isArray(body.voices) ? body.voices.filter((one): one is string => typeof one === "string") : [],
      default: typeof body.default === "string" ? body.default : "",
    };
  } catch {
    return { available: false, voices: [], default: "" };
  }
}
