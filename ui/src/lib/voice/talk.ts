/**
 * Push to talk, as a state machine with nothing of React or the browser in it.
 *
 * Hold right ⌥ (or the mic button), speak, let go: the words land in the composer and send a
 * moment later, long enough to read them and press Esc. Every way that can go sideways is a
 * transition here rather than an `if` in a component, so the tests can walk all of them — a
 * tap, a key repeat, a chord, the window losing focus, Esc in each phase, a mic that is refused
 * or missing, silence, a transcript arriving after the person gave up on it.
 *
 * **Every async result is checked against a generation.** Cancelling bumps it, so a microphone
 * that opens after you let go, or a transcript that arrives after Esc, finds itself stale and is
 * dropped rather than typed into the box — or worse, sent.
 *
 * **What it never does** is send words the person had no chance to see. A draft already in the
 * box gets the words appended and waits for ⏎; a window in the background gets them in the box
 * and waits; only an empty box with you looking at it sends on its own.
 */

/** Shorter than this, a press is a tap: of ⌥ on its way to something else (dropped without a
 *  word), or of the mic button (which then stays on until clicked again). */
export const TAP_MS = 300;
/** How long the words sit in the box before they go. Long enough to read a sentence and press
 *  Esc; short enough that talking still feels like sending. */
export const SEND_DELAY_MS = 1200;
/** The loudest a recording can peak at and still be silence: −38 dBFS of RMS over 50 ms.
 *  A laptop mic in a quiet room idles around 0.002, and speech at arm's length peaks past 0.05. */
export const SILENT_BELOW = 0.0125;
/** One recording's limit, matching the server's. */
export const MAX_MS = 5 * 60_000;
/** How long a note stays before it clears itself. */
export const NOTE_MS = 6000;

export type Via = "key" | "pointer";
export type Note = { text: string; tone: "info" | "error" };

export type TalkState =
  | { phase: "idle"; note: Note | null }
  /** Asking for the microphone. The first time, that is macOS's prompt. */
  | { phase: "opening"; via: Via }
  | { phase: "listening"; via: Via; since: number; latched: boolean; device: string }
  /** Recorded; waiting on the words. */
  | { phase: "hearing" }
  /** In the box, about to go. */
  | { phase: "sending"; text: string; since: number; until: number };

/** What a finished recording hands over. */
export type Take = { audio: Blob; ms: number; peak: number };

/** An open microphone. */
export interface Recording {
  /** What the system calls the input, for saying which one heard nothing. */
  readonly device: string;
  /** The current loudness, 0–1, for the meter. */
  level(): number;
  stop(): Promise<Take>;
  cancel(): void;
}

export interface TalkDeps {
  openMic(): Promise<Recording>;
  transcribe(audio: Blob, signal: AbortSignal): Promise<string>;
  /** What is in the box now. */
  draft(): string;
  /** Replace what is in the box. */
  put(text: string): void;
  /** Send what is in the box, the way the send button would — steering a running turn. */
  send(): void;
  /** Whether the words were an instruction to the window rather than a message — "stop",
   *  "send it", "allow" (see `commands.ts`) — and, if so, carried out. Returns the line to show
   *  for it ("" for none), or null when they are words for him. */
  command?(text: string): string | null;
  now?(): number;
  /** A timer; returns its cancel. */
  later?(run: () => void, ms: number): () => void;
}

export class Talk {
  private state: TalkState = { phase: "idle", note: null };
  private readonly listeners = new Set<() => void>();
  private readonly deps: Required<TalkDeps>;

  private recording: Recording | null = null;
  private pressedAt = 0;
  /** A release that arrived while the mic was still opening. */
  private releasedAt: number | null = null;
  private generation = 0;
  private aborter: AbortController | null = null;
  /** Whether the words may send on their own once they land. */
  private mayAutoSend = true;

  private cancelCountdown: (() => void) | null = null;
  private cancelLimit: (() => void) | null = null;
  private cancelNote: (() => void) | null = null;

  constructor(deps: TalkDeps) {
    this.deps = {
      now: () => Date.now(),
      later: (run, ms) => {
        const id = setTimeout(run, ms);
        return () => clearTimeout(id);
      },
      command: () => null,
      ...deps,
    };
  }

  getState = (): TalkState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** Loudness right now, for the meter; 0 when nothing is listening. */
  level(): number {
    return this.recording?.level() ?? 0;
  }

  /** Something is under way that Esc would end. */
  isBusy(): boolean {
    return this.state.phase !== "idle";
  }

  press(via: Via): void {
    const state = this.state;
    if (state.phase === "listening" && state.latched && via === "pointer") {
      this.finish();
      return;
    }
    if (state.phase === "sending") {
      // Talking again over a countdown means "wait, there's more": keep what is in the box, and
      // the next words are appended to it like any draft.
      this.stopCountdown();
      this.set({ phase: "idle", note: null });
    }
    if (this.state.phase !== "idle") return;
    this.start(via);
  }

  release(via: Via): void {
    const state = this.state;
    if (state.phase === "opening" && state.via === via) {
      this.releasedAt = this.deps.now();
      return;
    }
    if (state.phase !== "listening" || state.via !== via || state.latched) return;
    const held = this.deps.now() - this.pressedAt;
    if (held >= TAP_MS) {
      this.finish();
    } else if (via === "pointer") {
      this.set({ ...state, latched: true });
    } else {
      this.drop();
    }
  }

  /** Esc. Returns whether it meant anything here, so the key can be left to others when not. */
  escape(): boolean {
    switch (this.state.phase) {
      case "opening":
      case "listening":
      case "hearing":
        this.drop();
        return true;
      case "sending":
        this.stopCountdown();
        this.idle({ text: "Not sent. It's in the box to edit; ⏎ sends it.", tone: "info" });
        return true;
      default:
        return false;
    }
  }

  /** Another key while ⌥ was held — it was a chord, not a talk — or typing over a countdown. */
  interrupt(): void {
    const state = this.state;
    if ((state.phase === "opening" || state.phase === "listening") && state.via === "key") {
      this.drop();
    } else if (state.phase === "sending") {
      this.stopCountdown();
      this.idle(null);
    }
  }

  /** The window lost focus. A held key's (or held button's) release will never arrive, so the
   *  hold ends here; and nothing sends to a window nobody is looking at. A recording started with
   *  a click is different: it ends with a click, so it keeps listening while you look elsewhere. */
  blur(): void {
    switch (this.state.phase) {
      case "opening":
        this.drop();
        break;
      case "listening":
        if (this.state.latched) break;
        this.mayAutoSend = false;
        this.finish();
        break;
      case "hearing":
        this.mayAutoSend = false;
        break;
      case "sending":
        this.stopCountdown();
        this.idle({ text: "Not sent while the window was in the background. ⏎ sends it.", tone: "info" });
        break;
    }
  }

  dismissNote(): void {
    if (this.state.phase === "idle" && this.state.note) this.idle(null);
  }

  /** The composer is going away (or React is re-running its effects): close the mic, drop
   *  whatever is in flight so nothing lands in a box nobody is looking at, and clear the note.
   *  Not terminal — the same instance can be pressed again. */
  dispose(): void {
    this.drop();
    this.idle(null);
  }

  // ---------------------------------------------------------------------------------------- //

  private start(via: Via): void {
    const generation = ++this.generation;
    this.pressedAt = this.deps.now();
    this.releasedAt = null;
    this.mayAutoSend = true;
    this.cancelNote?.();
    this.set({ phase: "opening", via });

    this.deps.openMic().then(
      (recording) => {
        if (generation !== this.generation) {
          recording.cancel();
          return;
        }
        if (this.releasedAt !== null) {
          const held = this.releasedAt - this.pressedAt;
          if (via === "pointer" && held < TAP_MS) {
            this.listen(recording, via, true);
          } else {
            // Let go before the mic was even open — usually the first time, while macOS asked.
            recording.cancel();
            this.idle(held < TAP_MS ? null : { text: "The mic is ready now. Hold again and speak.", tone: "info" });
          }
          return;
        }
        this.listen(recording, via, false);
      },
      (error: unknown) => {
        if (generation !== this.generation) return;
        this.idle({ text: micProblem(error), tone: "error" });
      },
    );
  }

  private listen(recording: Recording, via: Via, latched: boolean): void {
    this.recording = recording;
    this.set({ phase: "listening", via, since: this.deps.now(), latched, device: recording.device });
    this.cancelLimit = this.deps.later(() => {
      if (this.state.phase === "listening") this.finish();
    }, MAX_MS);
  }

  private finish(): void {
    const recording = this.recording;
    if (!recording) return;
    this.recording = null;
    this.cancelLimit?.();
    this.cancelLimit = null;
    const generation = this.generation;
    const aborter = new AbortController();
    this.aborter = aborter;
    this.set({ phase: "hearing" });

    recording
      .stop()
      .then(async (take) => {
        if (generation !== this.generation) return;
        if (take.ms < TAP_MS) {
          this.idle({ text: "Too short to hear. Hold while you speak.", tone: "info" });
          return;
        }
        if (take.peak < SILENT_BELOW) {
          this.idle({
            text: `Nothing came through ${recording.device}. Check the input in System Settings → Sound.`,
            tone: "error",
          });
          return;
        }
        const text = await this.deps.transcribe(take.audio, aborter.signal);
        if (generation !== this.generation) return;
        this.landed(text.trim());
      })
      .catch((error: unknown) => {
        if (generation !== this.generation || aborter.signal.aborted) return;
        this.idle({ text: error instanceof Error ? error.message : String(error), tone: "error" });
      });
  }

  private landed(text: string): void {
    if (!text) {
      this.idle({ text: "Didn't catch any words. Try again a little closer to the mic.", tone: "info" });
      return;
    }
    const done = this.deps.command(text);
    if (done !== null) {
      this.idle(done ? { text: done, tone: "info" } : null);
      return;
    }
    const draft = this.deps.draft();
    if (draft.trim()) {
      this.deps.put(`${draft.trimEnd()} ${text}`);
      this.idle({ text: "Added to what you'd written. ⏎ sends it.", tone: "info" });
      return;
    }
    this.deps.put(text);
    if (!this.mayAutoSend) {
      this.idle({ text: "Not sent while the window was in the background. ⏎ sends it.", tone: "info" });
      return;
    }
    const now = this.deps.now();
    const generation = this.generation;
    this.set({ phase: "sending", text, since: now, until: now + SEND_DELAY_MS });
    this.cancelCountdown = this.deps.later(() => {
      this.cancelCountdown = null;
      if (generation !== this.generation || this.state.phase !== "sending") return;
      this.idle(null);
      // Only what was put there. If the box changed under the countdown, it is a draft now.
      if (this.deps.draft().trim() === text) this.deps.send();
    }, SEND_DELAY_MS);
  }

  /** End whatever is under way without a word, and make anything still in flight stale. */
  private drop(): void {
    this.generation++;
    this.recording?.cancel();
    this.recording = null;
    this.aborter?.abort();
    this.aborter = null;
    this.cancelLimit?.();
    this.cancelLimit = null;
    this.stopCountdown();
    if (this.state.phase !== "idle") this.idle(null);
  }

  private stopCountdown(): void {
    this.cancelCountdown?.();
    this.cancelCountdown = null;
  }

  private idle(note: Note | null): void {
    this.cancelNote?.();
    this.cancelNote = null;
    this.set({ phase: "idle", note });
    if (note) {
      this.cancelNote = this.deps.later(() => {
        this.cancelNote = null;
        if (this.state.phase === "idle" && this.state.note === note) this.set({ phase: "idle", note: null });
      }, NOTE_MS);
    }
  }

  private set(next: TalkState): void {
    this.state = next;
    for (const listener of this.listeners) listener();
  }
}

/** What a failed `getUserMedia` means, said so the person knows what to do about it. */
export function micProblem(error: unknown): string {
  const name = error instanceof DOMException || error instanceof Error ? error.name : "";
  switch (name) {
    case "NotAllowedError":
    case "SecurityError":
      return "Kith isn't allowed to use the microphone. Turn it on in System Settings → Privacy & Security → Microphone, then try again.";
    case "NotFoundError":
    case "OverconstrainedError":
      return "No microphone found. Connect one, or pick an input in System Settings → Sound.";
    case "NotReadableError":
    case "AbortError":
      return "The microphone wouldn't start. Another app may be using it.";
    case "NotSupportedError":
      return "This window can't reach a microphone.";
    default:
      return `The microphone wouldn't start${error instanceof Error && error.message ? `: ${error.message}` : "."}`;
  }
}
