import { describe, expect, it } from "vitest";

import { SPEECH_RATE, encodeWav, rms } from "./wav";

async function bytes(blob: Blob): Promise<DataView> {
  return new DataView(await blob.arrayBuffer());
}

const text = (view: DataView, at: number, length: number) =>
  String.fromCharCode(...Array.from({ length }, (_unused, i) => view.getUint8(at + i)));

describe("the WAV the server is sent", () => {
  it("is 16 kHz mono 16-bit PCM with a header that says so", async () => {
    const view = await bytes(encodeWav(new Float32Array(SPEECH_RATE)));
    expect(text(view, 0, 4)).toBe("RIFF");
    expect(text(view, 8, 4)).toBe("WAVE");
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(16_000);
    expect(view.getUint16(34, true)).toBe(16);
    expect(text(view, 36, 4)).toBe("data");
    expect(view.getUint32(40, true)).toBe(SPEECH_RATE * 2);
    expect(view.byteLength).toBe(44 + SPEECH_RATE * 2);
  });

  it("is typed as audio/wav, which is what the route reads the format from", () => {
    expect(encodeWav(new Float32Array(10)).type).toBe("audio/wav");
  });

  it("keeps the sign and scale of the samples, and clips instead of wrapping", async () => {
    const view = await bytes(encodeWav(new Float32Array([0, 1, -1, 0.5, 2, -2])));
    const at = (i: number) => view.getInt16(44 + i * 2, true);
    expect([at(0), at(1), at(2)]).toEqual([0, 32767, -32768]);
    expect(at(3)).toBe(16383);
    expect([at(4), at(5)]).toEqual([32767, -32768]);
  });
});

describe("loudness", () => {
  it("is zero for silence and for nothing", () => {
    expect(rms(new Float32Array(100))).toBe(0);
    expect(rms(new Float32Array(0))).toBe(0);
  });

  it("is the RMS of the window", () => {
    expect(rms(new Float32Array([0.5, -0.5, 0.5, -0.5]))).toBeCloseTo(0.5);
  });
});
