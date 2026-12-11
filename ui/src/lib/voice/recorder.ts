import type { Recording, Take } from "./talk";
import { rms, toSpeechWav } from "./wav";

/** How often loudness is read, for the meter and for the silence check. 50 ms is short enough to
 *  catch a single short word's peak and long enough to cost nothing. */
const SAMPLE_MS = 50;

/**
 * Open the microphone and start recording. Rejects with the `DOMException` `getUserMedia` gave —
 * `talk.micProblem` turns that into words.
 *
 * The microphone is held for the length of one recording and no longer: every stop and every
 * cancel ends the tracks, so the system's mic indicator goes out the moment you let go. Keeping
 * it open between presses would shave a hundred milliseconds off the next one, and would mean an
 * open microphone sitting behind a chat window all day.
 *
 * Echo cancellation, noise suppression and gain control are the browser's own, and on: speech is
 * what is wanted, and the room is not.
 */
export async function openMic(): Promise<Recording> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    throw new DOMException("no microphone API in this window", "NotSupportedError");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const track = stream.getAudioTracks()[0];

  let context: AudioContext | null = null;
  let current = 0;
  let peak = 0;
  let sampler: number | null = null;
  try {
    context = new AudioContext();
    // A context made without a recent gesture can start suspended, and a suspended analyser
    // reads all zeros — which the silence check would take for a dead mic and refuse a real
    // recording. Resume it; if it still will not run, skip the check rather than trust zeros.
    if (context.state === "suspended") await context.resume().catch(() => {});
    if (context.state !== "running") throw new Error("audio context not running");
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    context.createMediaStreamSource(stream).connect(analyser);
    const window_ = new Float32Array(analyser.fftSize);
    const sample = () => {
      analyser.getFloatTimeDomainData(window_);
      current = rms(window_);
      if (current > peak) peak = current;
    };
    sample();
    sampler = window.setInterval(sample, SAMPLE_MS);
  } catch {
    // No meter and no silence check is a worse recording, not a failed one: the peak is then
    // reported as unknown-but-loud so the words still go.
    peak = 1;
  }

  const type = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
  const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data);
  };
  recorder.start();
  const started = performance.now();

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    if (sampler !== null) window.clearInterval(sampler);
    for (const one of stream.getTracks()) one.stop();
    void context?.close().catch(() => {});
  };

  return {
    device: track?.label || "the microphone",
    level: () => current,
    stop: () =>
      new Promise<Take>((resolve, reject) => {
        recorder.onstop = () => {
          const ms = performance.now() - started;
          close();
          toSpeechWav(new Blob(chunks, { type: recorder.mimeType || "audio/webm" })).then(
            (audio) => resolve({ audio, ms, peak }),
            () => reject(new Error("The recording couldn't be read back. Try again.")),
          );
        };
        if (recorder.state === "inactive") recorder.onstop(new Event("stop"));
        else recorder.stop();
      }),
    cancel: () => {
      recorder.onstop = null;
      recorder.ondataavailable = null;
      if (recorder.state !== "inactive") recorder.stop();
      close();
    },
  };
}
