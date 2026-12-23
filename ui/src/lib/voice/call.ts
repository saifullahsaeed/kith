/**
 * Voice mode: a call with him, as a state machine with nothing of React or the browser in it.
 *
 * Turn it on and the microphone stays open. You talk; when you pause, what you said is written
 * down, shown for a moment, and sent. He works, and the start of his reply is read back. Then it
 * is your turn again — no key held, no box typed in.
 *
 * It sits beside `Talk` rather than inside it because it turns three of push to talk's rules over,
 * and a flag threaded through that machine would have had to un-say each of them:
 *
 * - **`Talk` never sends from a window you are not looking at.** A call exists for exactly that:
 *   talking to him while your eyes are on something else. So a call keeps listening and sending
 *   when the window is behind another one.
 * - **`Talk` only sends on its own into an empty box.** Here the words never go near the box. They
 *   are held by the call, shown in its bar, and sent from there — so whatever you had typed is
 *   still a draft when you come back to typing, and never rides along by accident.
 * - **`Talk` holds the mic for one recording.** A call holds it until you end it, and says so the
 *   whole time: the bar replaces the box, and the system's own indicator stays lit.
 *
 * One rule is kept, and made more of: **talking again means there is more.** A sentence with a
 * pause in the middle arrives as two utterances; the second joins the first instead of becoming a
 * second message, as long as it starts before the first has gone.
 *
 * Every async result is checked against a generation, as in `Talk`: ending the call bumps it, so
 * a transcript that lands afterwards is dropped rather than sent by a call that is over.
 */

import { matchCommand, type Situation, type VoiceCommand } from "./commands";
import type { Ear, EarEvents } from "./ear";
import { micProblem, type Note, type Take } from "./talk";

/** How long the words sit in the bar before they go. Shorter than push to talk's, because by the
 *  time they are on screen you have already been quiet for the pause that ended them plus the
 *  time it took to write them down — the chance to add to them has mostly been had. */
export const HOLD_MS = 900;
/** A call nobody has said anything in for this long, with him idle, is a forgotten open mic. */
export const IDLE_END_MS = 5 * 60_000;
/** How long a note stays. */
export const NOTE_MS = 5000;
/** After he stops speaking, before listening again: long enough for the room to stop ringing. */
export const AFTER_SPEECH_MS = 250;

export type CallState =
  | { phase: "off"; note: Note | null }
  /** Asking for the microphone. */
  | { phase: "opening" }
  | {
      phase: "on";
      device: string;
      muted: boolean;
      /** You are mid-sentence. */
      talking: boolean;
      /** Something you said is being written down. */
      hearing: boolean;
      /** Words heard and not yet sent. `until` is when they go; null while more may be coming. */
      pending: { text: string; since: number; until: number | null } | null;
      /** He is being read out. */
      speaking: boolean;
      note: Note | null;
    };

export interface CallDeps {
  openEar(events: EarEvents): Promise<Ear>;
  transcribe(audio: Blob, signal: AbortSignal): Promise<string>;
  /** What is true of the chat right now, for deciding whether words are a command. The call adds
   *  what only it knows: that it is on, whether it is speaking, whether words are waiting. */
  situation(): Omit<Situation, "call" | "speaking" | "waiting">;
  /** Carry out a command that is about the chat rather than the call. Returns a line to show. */
  run(command: VoiceCommand): string | null;
  /** Send words to him: a message when he is idle, a steer when he is working. */
  send(text: string): void;
  /** Words that had not gone when the call ended. They are handed back rather than lost. */
  keep(text: string): void;
  /** Say `text` aloud. Resolves when said or when `signal` stops it; never rejects. */
  speak(text: string, signal: AbortSignal): Promise<void>;
  /** Whether talking over him should stop him (the ear stays open while he speaks). */
  interruptible(): boolean;
  /** The call ended of its own accord — you said so, the mic went, or it sat forgotten — rather
   *  than by `end()`. Whoever keeps "voice mode is on" hears it here. */
  ended?(): void;
  now?(): number;
  later?(run: () => void, ms: number): () => void;
}

type On = Extract<CallState, { phase: "on" }>;

export class Call {
  private state: CallState = { phase: "off", note: null };
  private readonly listeners = new Set<() => void>();
  private readonly deps: Required<CallDeps>;

  private ear: Ear | null = null;
  private generation = 0;
  /** Transcriptions asked for and not yet back. */
  private inFlight = 0;
  /** Utterances are written down one at a time, so two halves of a sentence land in order. */
  private queue: Promise<void> = Promise.resolve();
  private aborter: AbortController | null = null;
  private voice: AbortController | null = null;
  /** The last thing read out, for "say that again". */
  private lastSaid = "";
  /** The utterance now being heard began by cutting him off, so a "stop" in it meant his voice. */
  private cutHimOff = false;

  private cancelHold: (() => void) | null = null;
  private cancelIdle: (() => void) | null = null;
  private cancelNote: (() => void) | null = null;
  private cancelResume: (() => void) | null = null;

  constructor(deps: CallDeps) {
    this.deps = {
      now: () => Date.now(),
      later: (run, ms) => {
        const id = setTimeout(run, ms);
        return () => clearTimeout(id);
      },
      ended: () => {},
      ...deps,
    };
  }

  getState = (): CallState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  isOn(): boolean {
    return this.state.phase !== "off";
  }

  /** Loudness right now, for the meter. */
  level(): number {
    return this.ear?.level() ?? 0;
  }

  start(): void {
    if (this.state.phase !== "off") return;
    const generation = ++this.generation;
    this.cancelNote?.();
    this.set({ phase: "opening" });
    this.deps.openEar(this.events(generation)).then(
      (ear) => {
        if (generation !== this.generation) {
          ear.close();
          return;
        }
        this.ear = ear;
        this.aborter = new AbortController();
        this.set({
          phase: "on",
          device: ear.device,
          muted: false,
          talking: false,
          hearing: false,
          pending: null,
          speaking: false,
          note: null,
        });
        this.touch();
      },
      (error: unknown) => {
        if (generation !== this.generation) return;
        this.off({ text: micProblem(error), tone: "error" });
        this.deps.ended();
      },
    );
  }

  /** End the call. Words that had not gone are handed back to the box. */
  end(note: Note | null = null): void {
    if (this.state.phase === "off") return;
    const unsent = this.state.phase === "on" ? this.state.pending?.text : "";
    this.generation++;
    this.ear?.close();
    this.ear = null;
    this.aborter?.abort();
    this.aborter = null;
    this.voice?.abort();
    this.voice = null;
    this.inFlight = 0;
    this.cutHimOff = false;
    for (const cancel of [this.cancelHold, this.cancelIdle, this.cancelResume]) cancel?.();
    this.cancelHold = this.cancelIdle = this.cancelResume = null;
    if (unsent) this.deps.keep(unsent);
    this.off(note);
  }

  /** The composer is going away. Not terminal: the same instance can be started again. */
  dispose(): void {
    this.end();
    this.cancelNote?.();
    this.cancelNote = null;
    if (this.state.phase === "off" && this.state.note) this.set({ phase: "off", note: null });
  }

  toggleMute(): void {
    const state = this.on();
    if (!state) return;
    this.patch({ muted: !state.muted });
    this.syncEar();
    this.touch();
  }

  /** Read `text` out. A reply already being read is replaced by this one. */
  say(text: string): void {
    const state = this.on();
    const words = text.trim();
    if (!state || !words) return;
    this.lastSaid = words;
    // You are in the middle of saying something, or it is on its way to him: talking over that
    // would be the one thing a call must not do. It is on screen, and "say that again" reads it.
    if (state.talking || state.hearing || state.pending) return;
    this.voice?.abort();
    const voice = new AbortController();
    this.voice = voice;
    this.cancelResume?.();
    this.cancelResume = null;
    this.patch({ speaking: true });
    this.syncEar();
    const generation = this.generation;
    void this.deps.speak(words, voice.signal).then(() => {
      if (generation !== this.generation || this.voice !== voice) return;
      this.voice = null;
      this.spoke();
    });
  }

  /** Stop reading out. Returns whether anything was being read. */
  quiet(): boolean {
    const state = this.on();
    if (!state?.speaking) return false;
    this.voice?.abort();
    this.voice = null;
    this.spoke();
    return true;
  }

  /** Esc: the words about to go, else his voice. Returns whether it meant anything. */
  escape(): boolean {
    const state = this.on();
    if (!state) return false;
    if (state.pending) {
      this.dropPending({ text: "Not sent.", tone: "info" });
      return true;
    }
    return this.quiet();
  }

  /** Send the waiting words now, without the rest of the hold. */
  sendNow(): void {
    const state = this.on();
    if (!state?.pending) return;
    this.stopHold();
    const text = state.pending.text;
    this.patch({ pending: null });
    this.touch();
    this.deps.send(text);
  }

  /** Show a line in the bar for a moment — the outcome of something a command started. */
  tell(text: string): void {
    if (text) this.note({ text, tone: "info" });
  }

  dismissNote(): void {
    if (this.state.phase === "off" && this.state.note) this.set({ phase: "off", note: null });
    else if (this.on()?.note) this.patch({ note: null });
  }

  // ---------------------------------------------------------------------------------------- //

  private events(generation: number): EarEvents {
    const live = () => generation === this.generation && this.state.phase === "on";
    return {
      onStart: () => {
        if (!live()) return;
        // More is coming: whatever was about to go waits for it.
        this.stopHold();
        const state = this.on();
        if (state?.pending) this.patch({ pending: { ...state.pending, until: null } });
        this.cutHimOff = this.quiet();
        this.patch({ talking: true });
        this.touch();
      },
      onDiscard: () => {
        if (!live()) return;
        this.cutHimOff = false;
        this.patch({ talking: false });
        this.settle();
      },
      onUtterance: (take) => {
        if (!live()) return;
        this.patch({ talking: false });
        this.hear(take, generation);
      },
      onLost: () => {
        if (generation !== this.generation) return;
        this.ear = null;
        this.hangUp({ text: "The microphone went away, so voice mode ended.", tone: "error" });
      },
    };
  }

  private hear(take: Take, generation: number): void {
    const signal = this.aborter?.signal;
    if (!signal) return;
    const cutHimOff = this.cutHimOff;
    this.cutHimOff = false;
    this.inFlight++;
    this.patch({ hearing: true });
    this.queue = this.queue.then(async () => {
      let text = "";
      let failed: string | null = null;
      try {
        if (generation === this.generation) text = (await this.deps.transcribe(take.audio, signal)).trim();
      } catch (error) {
        failed = error instanceof Error ? error.message : String(error);
      }
      if (generation !== this.generation) return;
      this.inFlight = Math.max(0, this.inFlight - 1);
      this.patch({ hearing: this.inFlight > 0 });
      if (failed !== null) this.note({ text: failed, tone: "error" });
      else if (text) this.landed(text, cutHimOff);
      this.settle();
    });
  }

  private landed(text: string, cutHimOff: boolean): void {
    const state = this.on();
    if (!state) return;
    this.touch();
    const command = matchCommand(text, {
      ...this.deps.situation(),
      call: true,
      // He was speaking when this was said, even though saying it is what stopped him.
      speaking: state.speaking || cutHimOff,
      waiting: state.pending !== null,
    });
    if (!command) {
      const pending = state.pending;
      this.patch({
        pending: {
          text: pending ? `${pending.text} ${text}` : text,
          since: pending?.since ?? this.deps.now(),
          until: null,
        },
      });
      return;
    }
    switch (command.kind) {
      case "quiet":
        this.quiet();
        return;
      case "repeat":
        if (this.lastSaid) this.say(this.lastSaid);
        else this.note({ text: "Nothing has been read out yet.", tone: "info" });
        return;
      case "send":
        this.sendNow();
        return;
      case "scratch":
        this.dropPending({ text: "Dropped.", tone: "info" });
        return;
      case "voiceOff":
        this.hangUp(null);
        return;
      case "nothing":
        this.note({ text: command.note, tone: "info" });
        return;
      default: {
        const said = this.deps.run(command);
        if (said) this.note({ text: said, tone: "info" });
      }
    }
  }

  /** Start the hold on waiting words once nothing more is on its way. */
  private settle(): void {
    const state = this.on();
    if (!state?.pending || state.pending.until !== null) return;
    if (state.talking || this.inFlight > 0) return;
    const text = state.pending.text;
    const generation = this.generation;
    const until = this.deps.now() + HOLD_MS;
    this.patch({ pending: { ...state.pending, until } });
    this.cancelHold = this.deps.later(() => {
      this.cancelHold = null;
      const now = this.on();
      if (generation !== this.generation || now?.pending?.text !== text) return;
      this.patch({ pending: null });
      this.touch();
      this.deps.send(text);
    }, HOLD_MS);
  }

  private dropPending(note: Note): void {
    this.stopHold();
    this.patch({ pending: null, note: null });
    this.note(note);
  }

  private stopHold(): void {
    this.cancelHold?.();
    this.cancelHold = null;
  }

  /** He has finished speaking, or been stopped. */
  private spoke(): void {
    this.patch({ speaking: false });
    this.touch();
    // Not at once: the last syllable is still in the room, and the mic would take it for yours.
    this.cancelResume?.();
    const generation = this.generation;
    this.cancelResume = this.deps.later(() => {
      this.cancelResume = null;
      if (generation === this.generation) this.syncEar();
    }, AFTER_SPEECH_MS);
  }

  /** The ear listens unless you muted it, or he is speaking and may not be talked over. */
  private syncEar(): void {
    const state = this.on();
    if (!state || !this.ear) return;
    const deaf = state.muted || (state.speaking && !this.deps.interruptible());
    if (deaf) this.ear.pause();
    else this.ear.resume();
  }

  /** Something happened, so the call is not forgotten. */
  private touch(): void {
    this.cancelIdle?.();
    const generation = this.generation;
    this.cancelIdle = this.deps.later(() => {
      this.cancelIdle = null;
      if (generation !== this.generation) return;
      const state = this.on();
      if (!state) return;
      // Quiet while he works is not abandonment — a long turn is the point of walking away.
      if (this.deps.situation().running || state.speaking || state.pending || state.talking) {
        this.touch();
        return;
      }
      this.hangUp({ text: "Voice mode ended after five quiet minutes.", tone: "info" });
    }, IDLE_END_MS);
  }

  /** End it from the inside, and say so to whoever thinks the mode is on. */
  private hangUp(note: Note | null): void {
    this.end(note);
    this.deps.ended();
  }

  private note(note: Note): void {
    if (!this.on()) return;
    this.cancelNote?.();
    this.patch({ note });
    this.cancelNote = this.deps.later(() => {
      this.cancelNote = null;
      if (this.on()?.note === note) this.patch({ note: null });
    }, NOTE_MS);
  }

  private off(note: Note | null): void {
    this.cancelNote?.();
    this.cancelNote = null;
    this.set({ phase: "off", note });
    if (note) {
      this.cancelNote = this.deps.later(() => {
        this.cancelNote = null;
        if (this.state.phase === "off" && this.state.note === note) this.set({ phase: "off", note: null });
      }, NOTE_MS + 2000);
    }
  }

  private on(): On | null {
    return this.state.phase === "on" ? this.state : null;
  }

  private patch(change: Partial<Omit<On, "phase">>): void {
    const state = this.on();
    if (state) this.set({ ...state, ...change });
  }

  private set(next: CallState): void {
    this.state = next;
    for (const listener of this.listeners) listener();
  }
}
