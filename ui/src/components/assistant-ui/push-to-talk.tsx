import { useAuiState, useComposerRuntime } from "@assistant-ui/react";
import { Loader2, MicIcon, MicOff, XIcon } from "lucide-react";
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useSyncExternalStore,
  type FC,
  type ReactNode,
} from "react";

import { TooltipIconButton } from "@/components/assistant-ui/tooltip-icon-button";
import { steerFromComposer } from "@/components/assistant-ui/composer-input/steer";
import { useVoiceCommands } from "@/components/assistant-ui/voice-commands";
import { transcribe } from "@/lib/backend/voice";
import { useTicking } from "@/lib/use-ticking";
import { cn } from "@/lib/utils";
import { matchCommand } from "@/lib/voice/commands";
import { registerTalk, subscribeTalkKey, talkKeyLabel } from "@/lib/voice/keys";
import { openMic } from "@/lib/voice/recorder";
import { useVoiceInputOff } from "@/lib/voice/served";
import { SEND_DELAY_MS, Talk, type TalkState } from "@/lib/voice/talk";

/**
 * Push to talk in the composer: hold the talk key (right ⌥ unless you chose another in
 * Settings → Conversation), or hold the mic button, speak, let go.
 *
 * The machine is `lib/voice/talk.ts` and the key is `lib/voice/keys.ts`; this file is the two
 * things you see — the mic button in the action row and a strip at the top of the box that says
 * what is happening — and the wiring of the machine to this composer.
 *
 * Sending goes the way the send button goes: an ordinary send when he is idle, a steer of the
 * running turn when he is not (`ComposerPrimitive.Send` would abort the turn — see `SteerButton`).
 */
const TalkContext = createContext<Talk | null>(null);

export const TalkProvider: FC<{ conversationId: string; children: ReactNode }> = ({ conversationId, children }) => {
  const composer = useComposerRuntime();
  const running = useAuiState((s) => s.thread.isRunning);
  const commands = useVoiceCommands(conversationId);
  /** Read when the words land, not when the machine was made. */
  const live = useRef({ running, conversationId });
  live.current = { running, conversationId };

  const talk = useMemo(
    () =>
      new Talk({
        openMic,
        transcribe: (audio, signal) => transcribe(audio, live.current.conversationId, signal).then((heard) => heard.text),
        draft: () => composer.getState().text,
        put: (text) => composer.setText(text),
        send: () => {
          const { running: busy, conversationId: here } = live.current;
          if (busy && here) void steerFromComposer(composer, here, composer.getState().text);
          else composer.send();
        },
        // "Stop", "send it", "allow": words for the window, not for him. See `lib/voice/commands`.
        command: (text) => {
          const found = matchCommand(text, {
            ...commands.situation(),
            call: false,
            speaking: false,
            waiting: composer.getState().text.trim().length > 0,
          });
          return found ? commands.run(found) : null;
        },
      }),
    [composer, commands],
  );

  useEffect(() => {
    const off = registerTalk(composer, talk);
    return () => {
      off();
      talk.dispose();
    };
  }, [composer, talk]);

  // A different chat in this pane is a different conversation: nothing heard for the last one
  // may land in this one's box.
  useEffect(() => () => talk.dispose(), [talk, conversationId]);

  return (
    <TalkContext.Provider value={talk}>
      {/* Typing or clicking in the box while the words count down means you are editing them:
          the countdown stops and the box is yours. `contents`, so this wrapper lays out nothing. */}
      <div
        className="contents"
        onKeyDownCapture={(event) => {
          if (talk.getState().phase === "sending" && event.key !== "Escape") talk.interrupt();
        }}
        onPointerDownCapture={() => {
          if (talk.getState().phase === "sending") talk.interrupt();
        }}
      >
        {children}
      </div>
    </TalkContext.Provider>
  );
};

function useTalk(): Talk | null {
  return useContext(TalkContext);
}

const IDLE: TalkState = { phase: "idle", note: null };

function useTalkState(talk: Talk | null): TalkState {
  return useSyncExternalStore(
    talk?.subscribe ?? noSubscribe,
    talk?.getState ?? idleState,
    idleState,
  );
}
const noSubscribe = () => () => {};
const idleState = () => IDLE;

/** How the talk key is written — "right ⌥" — following the choice in Settings; "" when off. */
export function useTalkKeyLabel(): string {
  const label = useSyncExternalStore(subscribeTalkKey, talkKeyLabel, () => "");
  // Voice input turned off in the settings: the key does nothing, so nothing says to hold it.
  return useVoiceInputOff() ? "" : label;
}

/** The mic in the action row. Hold it to talk; click it to start and click again to send. */
export const TalkButton: FC = () => {
  const talk = useTalk();
  const state = useTalkState(talk);
  const key = useTalkKeyLabel();
  const off = useVoiceInputOff();
  // Off in the settings is no button, not a button that answers with an error.
  if (!talk || off) return null;

  const listening = state.phase === "listening";
  const busy = state.phase === "opening" || state.phase === "hearing";
  const tooltip = listening
    ? state.latched
      ? "Click to send what you said"
      : "Let go to send"
    : `Hold to talk, or click to start${key ? ` — or hold ${key} anywhere` : ""}`;

  return (
    <TooltipIconButton
      tooltip={tooltip}
      side="top"
      type="button"
      variant="ghost"
      size="icon"
      aria-label={listening ? "Stop and send" : "Talk to Kith"}
      aria-pressed={listening}
      data-phase={state.phase}
      className={cn(
        "aui-composer-talk relative size-7 touch-none rounded-lg active:scale-100 [&_svg]:size-4",
        listening
          ? "bg-kith text-primary-foreground hover:bg-kith/90 hover:text-primary-foreground dark:hover:bg-kith/90"
          : "text-muted-foreground hover:text-foreground",
      )}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        // Not to the button: the caret stays in the box, where the words are about to go.
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        talk.press("pointer");
      }}
      onMouseDown={(event) => event.preventDefault()}
      onPointerUp={() => talk.release("pointer")}
      onPointerCancel={() => talk.release("pointer")}
      onClick={(event) => {
        // A click with no pointer under it — Enter or Space on the focused button, VoiceOver's
        // press — is a tap: start, and the next one sends. A mouse's own click (`detail` ≥ 1)
        // was already handled as the press and release above.
        if (event.detail !== 0) return;
        talk.press("pointer");
        talk.release("pointer");
      }}
    >
      {listening ? <LevelRing talk={talk} /> : null}
      {busy ? <Loader2 className="animate-spin" /> : <MicIcon className="relative" />}
    </TooltipIconButton>
  );
};

/** A ring that swells with your voice, so you can see the mic is hearing you. Driven by a frame
 *  loop writing a style, not by state: sixty renders a second of the action row to move a ring
 *  would be the expensive way to draw it. */
const LevelRing: FC<{ talk: Talk }> = ({ talk }) => {
  const ring = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    let frame = 0;
    const draw = () => {
      const level = Math.min(1, talk.level() * 6);
      if (ring.current) ring.current.style.transform = `scale(${1 + level * 0.45})`;
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [talk]);
  return (
    <span
      ref={ring}
      aria-hidden
      className="bg-kith/35 pointer-events-none absolute inset-0 rounded-lg transition-transform duration-75"
    />
  );
};

/**
 * What push to talk is doing, at the top of the box: listening (with a meter and the time),
 * writing it down, about to send, or why it did not. Nothing at all when idle with nothing to say.
 */
export const TalkStrip: FC = () => {
  const talk = useTalk();
  const state = useTalkState(talk);
  const now = useTicking(state.phase === "listening");
  if (!talk) return null;

  const row = "flex min-h-8 items-center gap-2 rounded-lg px-3 py-1.5 text-ui-xs";
  const hint = "text-muted-foreground/80 ms-auto shrink-0 truncate";

  switch (state.phase) {
    case "idle":
      if (!state.note) return null;
      return (
        <div
          role={state.note.tone === "error" ? "alert" : "status"}
          className={cn(row, state.note.tone === "error" ? "bg-destructive/10 text-destructive" : "bg-accent/60 text-foreground/85")}
        >
          {state.note.tone === "error" ? <MicOff className="size-3.5 shrink-0" /> : <MicIcon className="size-3.5 shrink-0 opacity-70" />}
          <span className="min-w-0 flex-1">{state.note.text}</span>
          <button
            type="button"
            aria-label="Dismiss"
            className="text-muted-foreground/70 hover:text-foreground shrink-0"
            onClick={() => talk.dismissNote()}
          >
            <XIcon className="size-3.5" />
          </button>
        </div>
      );
    case "opening":
      return (
        <div role="status" className={cn(row, "bg-accent/60 text-muted-foreground")}>
          <Loader2 className="size-3.5 shrink-0 animate-spin" />
          <span>Opening the mic…</span>
        </div>
      );
    case "listening": {
      const seconds = Math.max(0, Math.floor((now - state.since) / 1000));
      return (
        <div role="status" aria-live="polite" className={cn(row, "bg-kith-soft text-foreground")}>
          <span className="bg-kith size-2 shrink-0 animate-pulse rounded-full" aria-hidden />
          <span className="font-medium">Listening</span>
          <Meter talk={talk} />
          <span className="text-muted-foreground tabular-nums">
            {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, "0")}
          </span>
          <span className={hint}>
            {state.latched ? "click the mic to send · esc cancels" : state.via === "key" ? "let go to send · esc cancels" : "let go to send"}
          </span>
        </div>
      );
    }
    case "hearing":
      return (
        <div role="status" className={cn(row, "bg-accent/60 text-foreground/85")}>
          <Loader2 className="size-3.5 shrink-0 animate-spin" />
          <span>Writing down what you said…</span>
          <span className={hint}>esc cancels</span>
        </div>
      );
    case "sending":
      return (
        <div role="status" className={cn(row, "bg-accent/60 text-foreground/85 relative overflow-hidden")}>
          <span>Sending</span>
          <span className={hint}>esc to edit it first</span>
          {/* Drains over exactly the delay, so you can see how long there is to stop it. */}
          <span
            aria-hidden
            className="bg-kith absolute start-0 bottom-0 h-0.5 w-full origin-left"
            style={{ animation: `kith-talk-drain ${SEND_DELAY_MS}ms linear forwards` }}
          />
          <style>{"@keyframes kith-talk-drain { from { transform: scaleX(1) } to { transform: scaleX(0) } }"}</style>
        </div>
      );
  }
};

/** Five bars that follow the level, written by a frame loop like the ring. Voice mode's bar
 *  draws the same ones from its own microphone. */
export const Meter: FC<{ talk: { level(): number } }> = ({ talk }) => {
  const bars = useRef<(HTMLSpanElement | null)[]>([]);
  useEffect(() => {
    let frame = 0;
    const shape = [0.55, 0.8, 1, 0.8, 0.55];
    const draw = () => {
      const level = Math.min(1, talk.level() * 7);
      bars.current.forEach((bar, i) => {
        if (bar) bar.style.transform = `scaleY(${0.2 + 0.8 * level * (shape[i] ?? 1)})`;
      });
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [talk]);
  return (
    <span className="flex h-3.5 items-center gap-0.5" aria-hidden>
      {[0, 1, 2, 3, 4].map((i) => (
        <span
          key={i}
          ref={(node) => {
            bars.current[i] = node;
          }}
          className="bg-kith h-full w-0.5 origin-center rounded-full transition-transform duration-75"
          style={{ transform: "scaleY(0.2)" }}
        />
      ))}
    </span>
  );
};
