/**
 * Push to talk's one server call: a recording in, the words out.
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
