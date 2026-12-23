import { endLine, lineAudio, lineEvents, lineSay, placeLine, type LineEvent, type LineSay } from "@/lib/backend/voice";

/**
 * The call's wire: the microphone going up, his voice coming down, in this window.
 *
 * `ear.ts` cuts sentences out of the microphone and hands each one over when it ends. A call
 * does no cutting: everything the microphone hears goes up as it is heard, and the far end —
 * one model that listens and speaks — decides when a turn is over. That is where the speed
 * comes from, and why this is not the ear with a faster timer.
 *
 * **Up.** Samples leave in stretches of about a tenth of a second, one request at a time, each
 * numbered: a stretch that waited behind a slow one goes with the next, and one sent twice is
 * heard once. They keep going when muted, as silence, because the server takes a wire that has
 * gone quiet for a window that has gone.
 *
 * **Down.** The voice arrives faster than it is spoken, so each stretch is scheduled on the audio
 * clock behind the last. `stop` empties that schedule at once — it is what talking over him does —
 * and says how much of the reply was actually heard, which the far end needs to know what it said.
 *
 * Echo is the browser's to cancel (`echoCancellation`): through speakers the microphone hears
 * his voice too, and uncancelled he would hear himself and stop.
 */

export interface WireEvents {
  /** The far end has taken the call: it can be spoken to. */
  onOpen(): void;
  /** You started or stopped talking, as the far end hears it. */
  onSpeech(on: boolean): void;
  /** His voice became audible, or the last of it was played. */
  onSpeaking(on: boolean): void;
  /** More of what he is saying, as words. */
  onWords(item: string, text: string): void;
  onCall(call: { id: string; name: string; arguments: Record<string, unknown> }): void;
  onCost(dollars: number): void;
  onError(message: string): void;
  /** The call is over, and why. `status` is the HTTP status of a refused one. */
  onClosed(reason: string, status: number): void;
  /** The microphone went away. */
  onLost(): void;
}

export interface Wire {
  device: string;
  /** Loudness of the microphone right now, 0 to about 0.3. */
  level(): number;
  /** Send silence instead of the microphone. */
  mute(on: boolean): void;
  /** Stop his voice now. Says which reply was cut and how much of it had been heard. */
  stop(): { item: string; ms: number } | null;
  say(say: LineSay): void;
  close(): void;
}

/** Samples a second the far end takes and gives. */
export const LINE_RATE = 24000;
const FRAME = 2048;
/** Audio that could not be sent is kept this long, then the oldest of it goes. */
const MAX_BACKLOG_S = 5;

export async function openWire(events: WireEvents, options: { pause: string; interrupt: boolean }): Promise<Wire> {
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
    throw new DOMException("no microphone API in this window", "NotSupportedError");
  }
  // Both at once: the far end takes seconds to pick up, and the microphone need not wait for it.
  const [heard, placed] = await Promise.allSettled([
    navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    }),
    placeLine(options),
  ]);
  if (heard.status === "rejected" || placed.status === "rejected") {
    if (heard.status === "fulfilled") for (const one of heard.value.getTracks()) one.stop();
    if (placed.status === "fulfilled") endLine(placed.value.id);
    // The microphone's refusal first: it is the one the person can do something about.
    throw heard.status === "rejected" ? heard.reason : (placed as PromiseRejectedResult).reason;
  }
  const stream = heard.value;
  const line = placed.value;
  const track = stream.getAudioTracks()[0];

  let context: AudioContext;
  try {
    context = new AudioContext({ sampleRate: line.rate });
  } catch {
    context = new AudioContext();
  }
  if (context.state === "suspended") await context.resume().catch(() => {});
  if (context.state !== "running") {
    for (const one of stream.getTracks()) one.stop();
    void context.close().catch(() => {});
    endLine(line.id);
    throw new DOMException("the audio system would not start", "NotReadableError");
  }

  let closed = false;
  let muted = false;
  let level = 0;

  // --- up ---
  let seq = 0;
  let sending = false;
  let waiting: Int16Array[] = [];
  let waitingSamples = 0;

  const pump = () => {
    if (sending || closed || !waiting.length) return;
    const body = join(waiting, waitingSamples);
    waiting = [];
    waitingSamples = 0;
    sending = true;
    const number = ++seq;
    lineAudio(line.id, number, body.buffer as ArrayBuffer).then(
      (exists) => {
        sending = false;
        if (!exists) finish("gone", 0);
        else pump();
      },
      () => {
        // Not sent. The stretch is lost rather than replayed late over what he says next.
        sending = false;
        setTimeout(pump, 250);
      },
    );
  };

  const source = context.createMediaStreamSource(stream);
  // As in `ear.ts`: the one node that hands samples to this thread without a worklet file.
  const tap = context.createScriptProcessor(FRAME, 1, 1);
  const sink = context.createGain();
  sink.gain.value = 0;
  tap.onaudioprocess = (event) => {
    if (closed) return;
    const samples = event.inputBuffer.getChannelData(0);
    let sum = 0;
    for (let i = 0; i < samples.length; i++) sum += samples[i]! * samples[i]!;
    level = muted ? 0 : Math.sqrt(sum / samples.length);
    const pcm = muted ? new Int16Array(Math.round((samples.length * line.rate) / context.sampleRate)) : toPcm(samples, context.sampleRate, line.rate);
    waiting.push(pcm);
    waitingSamples += pcm.length;
    while (waitingSamples > MAX_BACKLOG_S * line.rate && waiting.length > 1) waitingSamples -= waiting.shift()!.length;
    pump();
  };
  source.connect(tap);
  tap.connect(sink);
  sink.connect(context.destination);

  // --- down ---
  let playing: AudioBufferSourceNode[] = [];
  let nextAt = 0;
  /** The reply being played: when its first stretch started, and how much of it is scheduled. */
  let item = "";
  let itemAt = 0;
  let itemMs = 0;
  /** A reply that was cut off: what is still arriving of it is not played. */
  let deaf = "";
  let audible = false;

  const setAudible = (on: boolean) => {
    if (audible === on) return;
    audible = on;
    events.onSpeaking(on);
  };

  const play = (from: string, data: string) => {
    if (closed || from === deaf) return;
    const samples = fromBase64Pcm(data);
    if (!samples.length) return;
    const buffer = context.createBuffer(1, samples.length, line.rate);
    buffer.getChannelData(0).set(samples);
    const node = context.createBufferSource();
    node.buffer = buffer;
    node.connect(context.destination);
    const at = Math.max(context.currentTime + 0.02, nextAt);
    if (from !== item || nextAt <= context.currentTime) {
      // A new reply, or one that ran dry and is starting again: the count starts here.
      if (from !== item) itemMs = 0;
      item = from;
      itemAt = at - itemMs / 1000;
    }
    node.start(at);
    nextAt = at + buffer.duration;
    itemMs += buffer.duration * 1000;
    playing.push(node);
    node.onended = () => {
      playing = playing.filter((one) => one !== node);
      if (!playing.length && !closed) setAudible(false);
    };
    setAudible(true);
  };

  const stop = (): { item: string; ms: number } | null => {
    if (!playing.length) return null;
    const heardMs = Math.max(0, Math.min(itemMs, (context.currentTime - itemAt) * 1000));
    for (const node of playing) {
      node.onended = null;
      try {
        node.stop();
      } catch {
        // Already ended.
      }
    }
    playing = [];
    nextAt = 0;
    deaf = item;
    setAudible(false);
    return item ? { item, ms: Math.round(heardMs) } : null;
  };

  // --- the far end's events ---
  const reading = new AbortController();
  let finished = false;
  const finish = (reason: string, status: number) => {
    if (finished) return;
    finished = true;
    events.onClosed(reason, status);
  };
  const take = (event: LineEvent) => {
    if (closed) return;
    switch (event.type) {
      case "open":
        events.onOpen();
        break;
      case "audio":
        play(event.item, event.data);
        break;
      case "words":
        if (event.item !== deaf) events.onWords(event.item, event.text);
        break;
      case "speech":
        events.onSpeech(event.on);
        break;
      case "call":
        events.onCall(event);
        break;
      case "cost":
        events.onCost(event.dollars);
        break;
      case "error":
        events.onError(event.message);
        break;
      case "closed":
        finish(event.reason, event.status);
        break;
      default:
        break;
    }
  };
  lineEvents(line.id, take, reading.signal).then(
    () => finish("dropped", 0),
    () => {
      if (!closed) finish("dropped", 0);
    },
  );

  track?.addEventListener("ended", () => {
    if (!closed) events.onLost();
  });

  return {
    device: track?.label ?? "",
    level: () => level,
    mute: (on) => {
      muted = on;
    },
    stop,
    say: (say) => {
      if (!closed) lineSay(line.id, say);
    },
    close: () => {
      if (closed) return;
      closed = true;
      finished = true;
      stop();
      reading.abort();
      endLine(line.id);
      tap.onaudioprocess = null;
      source.disconnect();
      tap.disconnect();
      sink.disconnect();
      for (const one of stream.getTracks()) one.stop();
      void context.close().catch(() => {});
    },
  };
}

function join(parts: Int16Array[], total: number): Int16Array {
  if (parts.length === 1) return parts[0]!;
  const whole = new Int16Array(total);
  let at = 0;
  for (const part of parts) {
    whole.set(part, at);
    at += part.length;
  }
  return whole;
}

/** Samples as the far end takes them: 16-bit, at its rate. */
export function toPcm(samples: Float32Array, from: number, to: number): Int16Array {
  const count = from === to ? samples.length : Math.round((samples.length * to) / from);
  const out = new Int16Array(count);
  const step = from / to;
  for (let i = 0; i < count; i++) {
    let value: number;
    if (from === to) value = samples[i]!;
    else {
      // Between two samples, the point between them. Speech survives it; this is not hi-fi.
      const at = i * step;
      const left = Math.floor(at);
      const a = samples[left] ?? 0;
      const b = samples[Math.min(left + 1, samples.length - 1)] ?? a;
      value = a + (b - a) * (at - left);
    }
    const clipped = Math.max(-1, Math.min(1, value));
    out[i] = clipped < 0 ? clipped * 0x8000 : clipped * 0x7fff;
  }
  return out;
}

/** His voice as it arrives — base64 of 16-bit samples — as samples to play. */
export function fromBase64Pcm(data: string): Float32Array {
  let raw: string;
  try {
    raw = atob(data);
  } catch {
    return new Float32Array(0);
  }
  const count = raw.length >> 1;
  const out = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    const value = raw.charCodeAt(i * 2) | (raw.charCodeAt(i * 2 + 1) << 8);
    out[i] = (value >= 0x8000 ? value - 0x10000 : value) / 0x8000;
  }
  return out;
}
