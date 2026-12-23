import type { Take } from "./talk";
import { END_MS, Endpointer, type EndpointOptions } from "./vad";
import { encodeWav, rms, SPEECH_RATE } from "./wav";

/** How much sound from before speech was noticed goes with it. Speech is declared `START_MS`
 *  after it begins, and a word's first consonant is quieter than what follows — without this
 *  every sentence would arrive with its first syllable missing. */
const PREROLL_MS = 350;
/** How much of the closing pause is kept: enough that the last word is not clipped, not the whole
 *  second of silence that proved the sentence was over. */
const TAIL_MS = 250;
/** Samples per frame: 32 ms at 16 kHz, which is as fine as an endpoint needs to be decided. */
const FRAME = 512;

export interface EarEvents {
  /** Speech has begun. */
  onStart(): void;
  /** A whole utterance, as the transcription endpoint takes it. */
  onUtterance(take: Take): void;
  /** What began turned out to be a noise. */
  onDiscard(): void;
  /** The microphone went away under the call — unplugged, or taken by the system. */
  onLost(): void;
}

/** An open microphone that hands over utterances as they end. */
export interface Ear {
  readonly device: string;
  /** The current loudness, 0–1, for the meter. */
  level(): number;
  /** Stop listening without closing the mic, and drop anything half-heard. */
  pause(): void;
  resume(): void;
  setEndMs(ms: number): void;
  close(): void;
}

/**
 * Open the microphone for a voice call: one stream, held until `close`, cut into utterances by
 * `Endpointer`.
 *
 * Not `recorder.ts`'s `MediaRecorder`, and the reason is the first syllable. A recorder started
 * when speech is noticed has already missed its start, and one left running cannot be cut — the
 * later pieces of a webm do not decode on their own. So the samples themselves are kept: a short
 * ring of what was just heard, which becomes the head of the utterance when one begins. They are
 * already the 16 kHz mono the speech model wants, so an utterance is a WAV header away from being
 * sent, with no decode step between the pause and the request.
 *
 * The readings are taken on the audio clock, not a timer, so the call keeps hearing when the
 * window is behind another one.
 *
 * Unlike push to talk, the mic stays open between sentences — that is what a call is — so the
 * system's indicator stays lit for as long as the mode is on, and goes out with `close`.
 */
export async function openEar(events: EarEvents, options: EndpointOptions = {}): Promise<Ear> {
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined") {
    throw new DOMException("no microphone API in this window", "NotSupportedError");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const track = stream.getAudioTracks()[0];

  let context: AudioContext;
  try {
    context = new AudioContext({ sampleRate: SPEECH_RATE });
  } catch {
    // A device that will not run at speech rate still records; the WAV says what rate it is.
    context = new AudioContext();
  }
  if (context.state === "suspended") await context.resume().catch(() => {});
  if (context.state !== "running") {
    for (const one of stream.getTracks()) one.stop();
    void context.close().catch(() => {});
    throw new DOMException("the audio system would not start", "NotReadableError");
  }
  const rate = context.sampleRate;
  const frameMs = (FRAME / rate) * 1000;
  const prerollFrames = Math.ceil(PREROLL_MS / frameMs);
  const tailFrames = Math.ceil(TAIL_MS / frameMs);

  const endpoint = new Endpointer(options);
  let endMs = options.endMs ?? END_MS;
  let paused = false;
  let closed = false;
  let current = 0;
  let peak = 0;
  /** The last few frames while nobody is speaking. */
  let ring: Float32Array[] = [];
  /** The utterance under way. */
  let held: Float32Array[] | null = null;

  const source = context.createMediaStreamSource(stream);
  // Deprecated for a decade and still the one node that hands samples to this thread without a
  // worklet file of its own to serve; the work per frame is a sum of 512 squares.
  const tap = context.createScriptProcessor(FRAME, 1, 1);
  // It only runs while it leads somewhere, so it leads to the speakers through a closed gate.
  const gate = context.createGain();
  gate.gain.value = 0;

  tap.onaudioprocess = (event) => {
    if (closed) return;
    const frame = new Float32Array(event.inputBuffer.getChannelData(0));
    current = rms(frame);
    if (paused) return;

    const edge = endpoint.feed(current, frameMs);
    if (held) {
      held.push(frame);
      if (current > peak) peak = current;
    } else {
      ring.push(frame);
      if (ring.length > prerollFrames) ring.shift();
    }

    if (edge === "start") {
      held = ring;
      ring = [];
      peak = current;
      events.onStart();
    } else if (edge === "discard") {
      held = null;
      events.onDiscard();
    } else if (edge === "end" && held) {
      const frames = held;
      held = null;
      // The pause that ended it is `endMs` of nothing; all but a tail of it is left behind.
      const closing = Math.max(0, Math.floor(endMs / frameMs) - tailFrames);
      const kept = frames.slice(0, Math.max(1, frames.length - closing));
      const samples = new Float32Array(kept.length * FRAME);
      kept.forEach((one, i) => samples.set(one, i * FRAME));
      events.onUtterance({ audio: encodeWav(samples, rate), ms: kept.length * frameMs, peak });
    }
  };
  source.connect(tap);
  tap.connect(gate);
  gate.connect(context.destination);

  const close = () => {
    if (closed) return;
    closed = true;
    tap.onaudioprocess = null;
    source.disconnect();
    tap.disconnect();
    gate.disconnect();
    for (const one of stream.getTracks()) one.stop();
    void context.close().catch(() => {});
  };
  if (track) {
    track.onended = () => {
      if (closed) return;
      close();
      events.onLost();
    };
  }

  return {
    device: track?.label || "the microphone",
    level: () => (paused || closed ? 0 : current),
    pause: () => {
      if (paused) return;
      paused = true;
      const midSentence = held !== null;
      held = null;
      ring = [];
      endpoint.reset();
      // Whoever was told speech began is owed its end.
      if (midSentence) events.onDiscard();
    },
    resume: () => {
      paused = false;
    },
    setEndMs: (ms) => {
      endMs = ms;
      endpoint.setEndMs(ms);
    },
    close,
  };
}
