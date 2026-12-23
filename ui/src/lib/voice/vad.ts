/**
 * Where an utterance starts and ends, decided from loudness alone.
 *
 * Push to talk never needed this: the key says when you start and when you stop. A voice call has
 * no key, so something has to decide that you have finished a sentence — and it is this, fed one
 * loudness reading per audio frame. Nothing of the browser in it, so the tests can play it a
 * sentence, a cough, a pause in the middle of a thought and a fan switching on.
 *
 * **The floor moves.** A fixed threshold is wrong in every room but the one it was tuned in. So
 * the quiet between sentences is tracked — quickly when it falls, slowly when it rises — and
 * speech is whatever stands well clear of it.
 *
 * **Steady is not speech.** A fan that switches on is as loud as a voice and arrives as fast, so
 * the floor alone cannot tell them apart in time. What can is that speech is never level: within
 * any second and a half of talking there is a gap between words a fraction as loud as the words.
 * A sound that holds its level that long is the room, however loud — it becomes the new floor,
 * and what "began" is dropped without being sent anywhere.
 */

import { SILENT_BELOW } from "./talk";

/** Loud for this long is the start of something said, not a click. */
export const START_MS = 90;
/** Quiet for this long after speech is the end of it. The one number worth choosing yourself:
 *  shorter answers sooner and cuts you off mid-thought more often. */
export const END_MS = 900;
/** Less voiced sound than this, in all, was a cough or a door. */
export const MIN_VOICED_MS = 250;
/** How far above the room speech has to stand. */
const CLEAR_OF_FLOOR = 3;
/** Once speaking, a little less than the start threshold still counts — the tail of a word is
 *  quieter than its start, and cutting on it would end every sentence a syllable early. */
const HOLD_AT = 0.7;
/** The floor may not rise past this however loud the room: beyond it there is no telling speech
 *  from noise, and a threshold above ordinary speech would hear nothing ever again. */
const FLOOR_CEILING = 0.025;
/** How long a sound has to hold its level to be the room rather than a voice… */
export const STEADY_MS = 1500;
/** …and what "holding its level" means: its quietest moment at least this much of its loudest. */
const STEADY_WITHIN = 0.6;

export type Edge =
  /** Speech began — a little while ago; see `Ear`'s pre-roll. */
  | "start"
  /** Speech ended, and there was enough of it to be worth transcribing. */
  | "end"
  /** It ended, and it was a noise rather than words. */
  | "discard"
  | null;

export interface EndpointOptions {
  endMs?: number;
  /** The longest one utterance may run before it is cut and sent as it stands. */
  maxMs?: number;
}

export class Endpointer {
  private floor = 0;
  private speaking = false;
  /** Loud time in a row, before speech is declared. */
  private run = 0;
  private voiced = 0;
  private quiet = 0;
  private total = 0;
  /** The last `STEADY_MS` of readings while speaking, as (level, ms) pairs. */
  private recent: { level: number; ms: number }[] = [];
  private recentMs = 0;
  private endMs: number;
  private readonly maxMs: number;

  constructor(options: EndpointOptions = {}) {
    this.endMs = options.endMs ?? END_MS;
    this.maxMs = options.maxMs ?? 5 * 60_000;
  }

  /** Whether an utterance is under way. */
  isSpeaking(): boolean {
    return this.speaking;
  }

  /** How long a pause ends an utterance, from now on. */
  setEndMs(ms: number): void {
    this.endMs = ms;
  }

  /** Forget the utterance under way, if any. What the room sounds like is kept. */
  reset(): void {
    this.speaking = false;
    this.run = this.voiced = this.quiet = this.total = 0;
    this.recent = [];
    this.recentMs = 0;
  }

  /** One frame: how loud it was (RMS, 0–1) and how long it lasted. */
  feed(level: number, ms: number): Edge {
    const threshold = Math.max(SILENT_BELOW, this.floor * CLEAR_OF_FLOOR);

    if (!this.speaking) {
      // Every idle frame moves the floor, loud ones included — slowly. That is what lets a new
      // steady noise stop counting as speech, and it costs nothing: a word crosses START_MS long
      // before the floor has moved a tenth of the way to it.
      const toward = level < this.floor ? 0.2 : 0.02;
      this.floor = Math.min(FLOOR_CEILING, this.floor + (level - this.floor) * toward);
      if (level <= threshold) {
        this.run = 0;
        return null;
      }
      this.run += ms;
      if (this.run < START_MS) return null;
      this.speaking = true;
      this.voiced = this.total = this.run;
      this.quiet = 0;
      this.run = 0;
      return "start";
    }

    this.total += ms;
    if (this.steady(level, ms)) {
      // The room got louder; nobody spoke. This level is the floor from here on.
      const mean = this.recent.reduce((sum, one) => sum + one.level, 0) / this.recent.length;
      this.floor = Math.min(FLOOR_CEILING, mean);
      this.reset();
      return "discard";
    }
    if (level > threshold * HOLD_AT) {
      this.voiced += ms;
      this.quiet = 0;
    } else {
      this.quiet += ms;
    }
    if (this.quiet < this.endMs && this.total < this.maxMs) return null;
    const worth = this.voiced >= MIN_VOICED_MS;
    this.reset();
    return worth ? "end" : "discard";
  }

  /** Whether the last `STEADY_MS` held one level, counting this frame. */
  private steady(level: number, ms: number): boolean {
    this.recent.push({ level, ms });
    this.recentMs += ms;
    while (this.recent.length > 1 && this.recentMs - (this.recent[0]?.ms ?? 0) >= STEADY_MS) {
      this.recentMs -= this.recent.shift()?.ms ?? 0;
    }
    if (this.recentMs < STEADY_MS) return false;
    let low = Infinity;
    let high = 0;
    for (const one of this.recent) {
      if (one.level < low) low = one.level;
      if (one.level > high) high = one.level;
    }
    return low >= high * STEADY_WITHIN;
  }
}
