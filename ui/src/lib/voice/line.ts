/**
 * The call, as a state machine with nothing of React or the browser in it.
 *
 * `Call` (`call.ts`) is voice mode done as a relay: a pause, a transcript, a turn, the reply read
 * out. `Line` is the same mode done as a conversation, and it is what voice mode uses whenever
 * the server can place one. The difference is who is on the other end of the microphone. There
 * it is a recorder. Here it is a voice — a model that hears and speaks in one piece, held open
 * for the length of the call — and the session doing the work is one step behind it:
 *
 * - **It answers at once**, because nothing is written down first. What you say is audio all the
 *   way to the model.
 * - **It decides what your words were.** Talk it answers itself. Work it hands to the session
 *   through its `work` tool — a new turn, or a steer into the one running — and the other tools
 *   look at the session, stop it, answer its question, move the window. This machine carries
 *   those tools out and gives the answer back; that is the whole join between voice and work.
 * - **You can talk over it.** The far end notices you first; the speaker is emptied the moment it
 *   says so, and it is told how much of its sentence you actually heard.
 *
 * What it cannot do is approve. There is no tool for a permission, on purpose: `voice-mode.tsx`
 * keeps the old ear open for exactly that, and matches "allow" in code.
 *
 * A call that drops — the half-hour limit, a lost connection — is placed again without being
 * asked. One that cannot be placed at all says so through `unavailable`, and voice mode falls
 * back to the relay.
 */

import { NoLine } from "@/lib/backend/voice";

import { micProblem, type Note } from "./talk";
import type { Wire, WireEvents } from "./wire";

/** A call nobody has said anything in for this long, with nothing running, is a forgotten open mic. */
export const IDLE_END_MS = 5 * 60_000;
export const NOTE_MS = 5000;
/** How long "passed on" stays in the bar. */
export const PASSED_MS = 6000;
/** After the voice stops, before the microphone is opened again, when it is shut while he speaks. */
export const AFTER_SPEECH_MS = 250;
/** Having said goodbye, the call ends when the goodbye has been heard — or after this, if it never comes. */
export const GOODBYE_MS = 6000;
/** A call that keeps dropping is not placed again for ever. */
export const MAX_REDIALS = 3;
/** One that stayed up this long was a real call, and the count starts over. */
export const STEADY_MS = 60_000;

export type Passed = { text: string; how: string };

export type LineState =
  | { phase: "off"; note: Note | null }
  /** Asking for the microphone and placing the call. */
  | { phase: "opening" }
  | {
      phase: "on";
      device: string;
      muted: boolean;
      /** You are mid-sentence, as the far end hears it. */
      talking: boolean;
      /** His voice is audible. */
      speaking: boolean;
      /** What he is saying, as far as it has come. */
      words: string;
      /** What was last handed to the session, for a few seconds. */
      passed: Passed | null;
      note: Note | null;
      /** What the call has cost so far. */
      dollars: number;
    };

/** What the voice can do to the chat. Each answers with what it should know about how that went. */
export interface LineTools {
  work(message: string, when: "now" | "after"): Promise<Record<string, unknown>>;
  look(): Record<string, unknown>;
  stop(): Record<string, unknown>;
  answer(option: number | null, text: string): Record<string, unknown> | Promise<Record<string, unknown>>;
  /** `new_chat`, `next_tab`, `previous_tab`, `close_tab`, `fold`. Ending the call is the machine's own. */
  window(action: string): Record<string, unknown>;
}

export interface LineDeps {
  open(events: WireEvents): Promise<Wire>;
  tools: LineTools;
  /** Whether the session is working — a quiet call is not a forgotten one while it is. */
  working(): boolean;
  /** Whether talking over him stops him. Off, the microphone is shut while he speaks instead. */
  interruptible(): boolean;
  /** The call ended of its own accord, rather than by `end()`. */
  ended?(): void;
  /** No call can be placed here. Voice mode should carry on the other way. */
  unavailable?(why: string): void;
  now?(): number;
  later?(run: () => void, ms: number): () => void;
}

type On = Extract<LineState, { phase: "on" }>;

/** Closings that mean the call could not be placed, as opposed to having ended. */
const NEVER_OPENED = new Set(["refused", "rejected", "unreachable"]);
/** Closings worth placing the call again for. */
const WORTH_REDIALLING = new Set(["limit", "dropped", "idle", "silent", "failed", "gone"]);

export class Line {
  private state: LineState = { phase: "off", note: null };
  private readonly listeners = new Set<() => void>();
  private readonly deps: Required<LineDeps>;

  private wire: Wire | null = null;
  private generation = 0;
  private opened = false;
  private openedAt = 0;
  private redials = 0;
  /** The reply whose words are in `words`. */
  private wordsOf = "";
  /** "Goodbye" has been asked for: the call ends when it has been said. */
  private leaving = false;

  private cancelIdle: (() => void) | null = null;
  private cancelNote: (() => void) | null = null;
  private cancelPassed: (() => void) | null = null;
  private cancelGate: (() => void) | null = null;
  private cancelLeave: (() => void) | null = null;

  constructor(deps: LineDeps) {
    this.deps = {
      now: () => Date.now(),
      later: (run, ms) => {
        const id = setTimeout(run, ms);
        return () => clearTimeout(id);
      },
      ended: () => {},
      unavailable: () => {},
      ...deps,
    };
  }

  getState = (): LineState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  isOn(): boolean {
    return this.state.phase !== "off";
  }

  level(): number {
    return this.wire?.level() ?? 0;
  }

  start(): void {
    if (this.state.phase !== "off") return;
    this.redials = 0;
    this.cancelNote?.();
    this.dial();
  }

  /** End the call. What is on its way is dropped. */
  end(note: Note | null = null): void {
    if (this.state.phase === "off" && !note) return;
    this.generation++;
    this.clearTimers();
    this.wire?.close();
    this.wire = null;
    this.opened = false;
    this.leaving = false;
    this.set({ phase: "off", note });
    if (note) this.cancelNote = this.deps.later(() => this.dismissNote(), NOTE_MS * 2);
  }

  dispose(): void {
    this.end();
    this.cancelNote?.();
    this.listeners.clear();
  }

  toggleMute(): void {
    const on = this.on();
    if (!on) return;
    const muted = !on.muted;
    this.set({ ...on, muted, talking: false });
    this.gate();
    this.idle();
  }

  /** Something for him to say something about: the work finished, a question, a permission. */
  say(text: string): void {
    if (this.on() && this.opened) this.wire?.say({ kind: "tell", text, speak: true });
  }

  /** Something for him to know and not say. */
  know(text: string): void {
    if (this.on() && this.opened) this.wire?.say({ kind: "tell", text, speak: false });
  }

  /** Esc: stop his voice. Returns whether there was anything to stop. */
  escape(): boolean {
    const on = this.on();
    if (!on?.speaking) return false;
    this.cutOff();
    this.wire?.say({ kind: "hush" });
    return true;
  }

  /** Show a line in the bar for a few seconds. */
  tell(text: string, tone: Note["tone"] = "info"): void {
    const on = this.on();
    if (!on || !text) return;
    this.cancelNote?.();
    this.set({ ...on, note: { text, tone } });
    this.cancelNote = this.deps.later(() => this.dismissNote(), NOTE_MS);
  }

  dismissNote(): void {
    this.cancelNote?.();
    this.cancelNote = null;
    if (this.state.phase === "off") {
      if (this.state.note) this.set({ phase: "off", note: null });
      return;
    }
    const on = this.on();
    if (on?.note) this.set({ ...on, note: null });
  }

  // --- placing it -----------------------------------------------------------------------------

  private dial(): void {
    const generation = ++this.generation;
    this.opened = false;
    this.wordsOf = "";
    this.set({ phase: "opening" });
    this.deps.open(this.events(generation)).then(
      (wire) => {
        if (generation !== this.generation) {
          wire.close();
          return;
        }
        this.wire = wire;
        // Still `opening`: the microphone is ours and already going up, but nobody has picked up.
      },
      (error: unknown) => {
        if (generation !== this.generation) return;
        if (error instanceof NoLine) {
          this.end();
          this.deps.unavailable("none");
          return;
        }
        const mic = error instanceof DOMException;
        this.hangUp({
          text: mic ? micProblem(error) : error instanceof Error && error.message ? error.message : "Couldn't place the call.",
          tone: "error",
        });
      },
    );
  }

  private events(generation: number): WireEvents {
    const live = () => generation === this.generation;
    return {
      onOpen: () => {
        if (!live() || this.opened) return;
        this.opened = true;
        this.openedAt = this.deps.now();
        this.set({
          phase: "on",
          device: this.wire?.device ?? "",
          muted: false,
          talking: false,
          speaking: false,
          words: "",
          passed: null,
          note: null,
          dollars: 0,
        });
        this.idle();
      },
      onSpeech: (talking) => {
        const on = live() ? this.on() : null;
        if (!on || on.muted) return;
        if (talking) {
          this.idle();
          if (this.deps.interruptible() && on.speaking) this.cutOff();
        }
        const now = this.on();
        if (now) this.set({ ...now, talking });
      },
      onSpeaking: (speaking) => {
        const on = live() ? this.on() : null;
        if (!on) return;
        this.set({ ...on, speaking, words: speaking ? on.words : "" });
        this.gate();
        if (!speaking && this.leaving) this.hangUp(null);
      },
      onWords: (item, text) => {
        const on = live() ? this.on() : null;
        if (!on) return;
        const words = item === this.wordsOf ? on.words + text : text;
        this.wordsOf = item;
        this.set({ ...on, words });
      },
      onCall: (call) => {
        if (live()) void this.carryOut(call, generation);
      },
      onCost: (dollars) => {
        const on = live() ? this.on() : null;
        if (on) this.set({ ...on, dollars });
      },
      onError: (message) => {
        if (live()) this.tell(message || "Something went wrong on the call.", "error");
      },
      onClosed: (reason, status) => {
        if (live()) this.closed(reason, status);
      },
      onLost: () => {
        if (live()) this.hangUp({ text: "The microphone went away — voice mode is off.", tone: "error" });
      },
    };
  }

  private closed(reason: string, status: number): void {
    const wasOpen = this.opened;
    const lasted = wasOpen ? this.deps.now() - this.openedAt : 0;
    this.wire?.close();
    this.wire = null;
    if (!wasOpen && NEVER_OPENED.has(reason)) {
      this.end();
      this.deps.unavailable(status ? `${reason} ${status}` : reason);
      return;
    }
    if (reason === "replaced") {
      this.hangUp({ text: "The call was taken by another window.", tone: "info" });
      return;
    }
    if (WORTH_REDIALLING.has(reason)) {
      if (lasted > STEADY_MS) this.redials = 0;
      if (this.redials < MAX_REDIALS) {
        this.redials++;
        this.clearTimers();
        this.dial();
        return;
      }
      this.hangUp({ text: "The call keeps dropping — voice mode is off.", tone: "error" });
      return;
    }
    this.hangUp(null);
  }

  // --- the tools ------------------------------------------------------------------------------

  private async carryOut(
    call: { id: string; name: string; arguments: Record<string, unknown> },
    generation: number,
  ): Promise<void> {
    this.idle();
    let result: Record<string, unknown>;
    try {
      result = await this.run(call.name, call.arguments);
    } catch (error) {
      result = { ok: false, note: error instanceof Error ? error.message : "That did not work." };
    }
    if (generation !== this.generation) return;
    this.wire?.say({ kind: "result", id: call.id, output: JSON.stringify(result) });
  }

  private async run(name: string, given: Record<string, unknown>): Promise<Record<string, unknown>> {
    const { tools } = this.deps;
    switch (name) {
      case "work": {
        const message = typeof given.message === "string" ? given.message.trim() : "";
        if (!message) return { ok: false, note: "There was nothing to pass on. Ask them to say it again." };
        const result = await tools.work(message, given.when === "after" ? "after" : "now");
        if (typeof result.state === "string") this.passed({ text: message, how: result.state });
        return result;
      }
      case "look":
        return tools.look();
      case "stop_work":
        return tools.stop();
      case "answer": {
        const option = typeof given.option === "number" && given.option >= 1 ? Math.floor(given.option) : null;
        return tools.answer(option, typeof given.text === "string" ? given.text.trim() : "");
      }
      case "window": {
        const action = typeof given.action === "string" ? given.action : "";
        if (action === "end_call") {
          this.leaving = true;
          this.cancelLeave?.();
          this.cancelLeave = this.deps.later(() => this.hangUp(null), GOODBYE_MS);
          return { ok: true, note: "The call ends when you have said goodbye. Say it in two or three words." };
        }
        return tools.window(action);
      }
      default:
        return { ok: false, note: "There is no such tool." };
    }
  }

  private passed(passed: Passed): void {
    const on = this.on();
    if (!on) return;
    this.cancelPassed?.();
    this.set({ ...on, passed });
    this.cancelPassed = this.deps.later(() => {
      const now = this.on();
      if (now?.passed) this.set({ ...now, passed: null });
    }, PASSED_MS);
  }

  // --- the speaker and the microphone ---------------------------------------------------------

  /** Empty the speaker, and tell the far end how much of that reply was heard. */
  private cutOff(): void {
    const cut = this.wire?.stop();
    if (cut) this.wire?.say({ kind: "cut", item: cut.item, ms: cut.ms });
  }

  /**
   * What goes up the wire: the microphone, or silence. Silence when muted — and, when talking
   * over him is off, while he speaks and for a moment after, so he never hears himself.
   */
  private gate(): void {
    const on = this.on();
    if (!on || !this.wire) return;
    this.cancelGate?.();
    this.cancelGate = null;
    if (on.muted || (on.speaking && !this.deps.interruptible())) {
      this.wire.mute(true);
      return;
    }
    if (this.deps.interruptible()) {
      this.wire.mute(false);
      return;
    }
    this.cancelGate = this.deps.later(() => {
      const now = this.on();
      if (now && !now.muted && !now.speaking) this.wire?.mute(false);
    }, AFTER_SPEECH_MS);
  }

  // --- ending on its own ----------------------------------------------------------------------

  private idle(): void {
    this.cancelIdle?.();
    this.cancelIdle = this.deps.later(() => {
      const on = this.on();
      if (!on) return;
      if (this.deps.working() || on.speaking || on.talking) {
        this.idle();
        return;
      }
      this.hangUp({ text: "Voice mode ended — nothing was said for five minutes.", tone: "info" });
    }, IDLE_END_MS);
  }

  /** End it from the inside, and say so to whoever keeps "voice mode is on". */
  private hangUp(note: Note | null): void {
    this.end(note);
    this.deps.ended();
  }

  private clearTimers(): void {
    for (const cancel of [this.cancelIdle, this.cancelNote, this.cancelPassed, this.cancelGate, this.cancelLeave]) cancel?.();
    this.cancelIdle = this.cancelNote = this.cancelPassed = this.cancelGate = this.cancelLeave = null;
  }

  private on(): On | null {
    return this.state.phase === "on" ? this.state : null;
  }

  private set(next: LineState): void {
    this.state = next;
    for (const listener of this.listeners) listener();
  }
}
