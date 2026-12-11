/**
 * Audio as the transcription endpoint takes it best: 16 kHz, mono, 16-bit PCM WAV.
 *
 * WAV because it is the one format every speech model on OpenRouter accepts — a `MediaRecorder`
 * gives webm/opus, which some do and some do not, and finding out per model is a 400 in front of
 * the person. 16 kHz because that is what speech models run at internally: sending 48 kHz only
 * triples the upload for the model to throw away. Ten seconds is 320 KB.
 */

export const SPEECH_RATE = 16_000;

/** PCM samples (−1…1) as a WAV file. */
export function encodeWav(samples: Float32Array, rate: number = SPEECH_RATE): Blob {
  const data = samples.length * 2;
  const buffer = new ArrayBuffer(44 + data);
  const view = new DataView(buffer);
  const ascii = (at: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(at + i, text.charCodeAt(i));
  };
  ascii(0, "RIFF");
  view.setUint32(4, 36 + data, true);
  ascii(8, "WAVE");
  ascii(12, "fmt ");
  view.setUint32(16, 16, true); // fmt chunk size
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  ascii(36, "data");
  view.setUint32(40, data, true);
  for (let i = 0; i < samples.length; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i] ?? 0));
    view.setInt16(44 + i * 2, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}

/** Root-mean-square loudness of a window of samples, 0–1. */
export function rms(samples: Float32Array): number {
  if (samples.length === 0) return 0;
  let sum = 0;
  for (const sample of samples) sum += sample * sample;
  return Math.sqrt(sum / samples.length);
}

/**
 * Whatever the recorder produced, as speech-rate mono WAV.
 *
 * The browser decodes its own recording and an `OfflineAudioContext` with one channel at 16 kHz
 * does the downmix and the resampling in one render, filtered properly — which a hand-written
 * decimation loop would not be.
 */
export async function toSpeechWav(recorded: Blob): Promise<Blob> {
  const bytes = await recorded.arrayBuffer();
  const decoder = new AudioContext();
  let decoded: AudioBuffer;
  try {
    decoded = await decoder.decodeAudioData(bytes);
  } finally {
    void decoder.close();
  }
  const frames = Math.max(1, Math.ceil(decoded.duration * SPEECH_RATE));
  const offline = new OfflineAudioContext(1, frames, SPEECH_RATE);
  const source = offline.createBufferSource();
  source.buffer = decoded;
  source.connect(offline.destination);
  source.start();
  const rendered = await offline.startRendering();
  return encodeWav(rendered.getChannelData(0), SPEECH_RATE);
}
