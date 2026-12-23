/**
 * Voice's server calls: a recording in and the words out, his words in and the sound out, and
 * the call — the microphone up and a live voice down.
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

export type Voices = {
  /** Replies can be spoken in a voice of his own. */
  available: boolean;
  voices: string[];
  default: string;
  /** A live call can be placed. */
  line: boolean;
  /** A recording can be transcribed. */
  hear: boolean;
  /** The install has an OpenRouter connection at all. */
  connected: boolean;
  /** The models as set, "" for one turned off. Null from a server that does not say — one from
   *  before they were settings, or one that could not be reached — which is not "off". */
  models: { hear: string; speak: string; call: string } | null;
};

/** The voices on offer. `available: false` (and on any failure) means only the system's own;
 *  `line` is whether a live call can be placed. */
export async function voices(): Promise<Voices> {
  const none: Voices = { available: false, voices: [], default: "", line: false, hear: false, connected: false, models: null };
  try {
    const response = await fetch("/api/voice/voices");
    if (!response.ok) return none;
    const body = (await response.json()) as Partial<Voices>;
    const set = body.models && typeof body.models === "object" ? (body.models as Record<string, unknown>) : null;
    const named = (key: string) => (typeof set?.[key] === "string" ? (set[key] as string) : "");
    return {
      available: Boolean(body.available),
      voices: Array.isArray(body.voices) ? body.voices.filter((one): one is string => typeof one === "string") : [],
      default: typeof body.default === "string" ? body.default : "",
      line: Boolean(body.line),
      // A server from before it said: hearing was simply whether it was connected.
      hear: typeof body.hear === "boolean" ? body.hear : Boolean(body.available),
      connected: typeof body.connected === "boolean" ? body.connected : Boolean(body.available),
      models: set ? { hear: named("hear"), speak: named("speak"), call: named("call") } : null,
    };
  } catch {
    return none;
  }
}

// --- the call ------------------------------------------------------------------------------------

/** This server cannot place a call at all — no OpenRouter connection, or a server from before
 *  calls — as opposed to failing to place this one. */
export class NoLine extends Error {}

export type PlacedLine = { id: string; rate: number };

/** What the call sends down. `n` numbers them. */
export type LineEvent =
  | { type: "open" }
  | { type: "audio"; item: string; data: string }
  | { type: "words"; item: string; text: string }
  | { type: "speech"; on: boolean }
  | { type: "response"; state: string }
  | { type: "call"; id: string; name: string; arguments: Record<string, unknown> }
  | { type: "cost"; dollars: number }
  | { type: "error"; code: string; message: string }
  | { type: "closed"; reason: string; status: number }
  | { type: "beat" };

/** What the call can be told. */
export type LineSay =
  | { kind: "result"; id: string; output: string }
  | { kind: "tell"; text: string; speak: boolean }
  | { kind: "cut"; item: string; ms: number }
  | { kind: "hush" };

export async function placeLine(options: { pause: string; interrupt: boolean }, signal?: AbortSignal): Promise<PlacedLine> {
  const init: RequestInit = {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
  };
  if (signal) init.signal = signal;
  const response = await fetch("/api/voice/line", init);
  if (response.status === 404 || response.status === 405 || response.status === 409) throw new NoLine();
  const body = (await response.json().catch(() => ({}))) as { id?: unknown; rate?: unknown; error?: unknown };
  if (!response.ok || typeof body.id !== "string") {
    throw new Error(typeof body.error === "string" && body.error ? body.error : `Couldn't place the call (${response.status}).`);
  }
  return { id: body.id, rate: typeof body.rate === "number" ? body.rate : 24000 };
}

/**
 * The call's events, one at a time, until it closes or `signal` stops the reading. Resolves when
 * the stream ends for any reason; whoever reads decides what an ending without `closed` means.
 */
export async function lineEvents(id: string, onEvent: (event: LineEvent) => void, signal: AbortSignal): Promise<void> {
  const response = await fetch(`/api/voice/line/${id}/events`, { signal });
  if (!response.ok || !response.body) throw new Error(`The call's line did not open (${response.status}).`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    rest += decoder.decode(value, { stream: true });
    let at = rest.indexOf("\n");
    while (at >= 0) {
      const line = rest.slice(0, at);
      rest = rest.slice(at + 1);
      if (line) {
        try {
          onEvent(JSON.parse(line) as LineEvent);
        } catch {
          // A line that is not JSON is not an event. The next one may be.
        }
      }
      at = rest.indexOf("\n");
    }
  }
}

/** A stretch of the microphone: 16-bit mono PCM. Resolves to whether the call still exists. */
export async function lineAudio(id: string, seq: number, pcm: ArrayBuffer): Promise<boolean> {
  const response = await fetch(`/api/voice/line/${id}/audio?seq=${seq}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: pcm,
  });
  return response.status !== 404;
}

export function lineSay(id: string, say: LineSay): void {
  void fetch(`/api/voice/line/${id}/say`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(say),
  }).catch(() => {});
}

export function endLine(id: string): void {
  void fetch(`/api/voice/line/${id}`, { method: "DELETE", keepalive: true }).catch(() => {});
}
