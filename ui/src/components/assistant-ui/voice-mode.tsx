import { useAuiState, useComposerRuntime, useThreadRuntime } from "@assistant-ui/react";
import { useQueryClient } from "@tanstack/react-query";
import { AudioLines, Keyboard, Loader2, MicIcon, MicOff, Square, Volume2, XIcon } from "lucide-react";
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

import { SUBJECT, VERB } from "@/components/assistant-ui/permission-prompt";
import { Meter } from "@/components/assistant-ui/push-to-talk";
import { TooltipIconButton } from "@/components/assistant-ui/tooltip-icon-button";
import { useVoiceCommands } from "@/components/assistant-ui/voice-commands";
import { usePermissions } from "@/hooks/use-permissions";
import { useIsActiveComposer } from "@/lib/active-composer";
import type { PermissionRequest } from "@/lib/backend";
import { transcribe } from "@/lib/backend/voice";
import { steerTurn, stopTurn } from "@/lib/commands";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import { Call, HOLD_MS, type CallState } from "@/lib/voice/call";
import { openEar } from "@/lib/voice/ear";
import {
  claimVoice,
  markSpoken,
  releaseVoice,
  setVoiceMode,
  useOwnsVoice,
  useVoiceUnclaimed,
} from "@/lib/voice/mode";
import { PAUSES, subscribeVoicePrefs, voicePrefs } from "@/lib/voice/prefs";
import { finalAnswer, spokenReply } from "@/lib/voice/speakable";
import { say } from "@/lib/voice/speaker";

/**
 * Voice mode in the composer: the box you type in steps aside for a bar that listens.
 *
 * Turn it on — the button beside the mic, `/voice`, or saying "voice mode" into push to talk —
 * and you talk to him the way you would on a call. A pause sends what you said; he works; the
 * start of his reply is read back; a permission or a question he raises is read out and answered
 * by saying "allow" or "option two". The machine is `lib/voice/call.ts`; this file is what you
 * see of it and its wiring to this chat.
 *
 * The mode is the window's and the call is one chat's (`lib/voice/mode.ts`): it stays with the
 * chat it was started in while that chat is on screen, whatever else you click on, and moves to
 * the chat in front when its own goes away or you say "new chat".
 */
const CallContext = createContext<Call | null>(null);

export const VoiceMode: FC<{ conversationId: string; children: ReactNode }> = ({ conversationId, children }) => {
  const composer = useComposerRuntime();
  const thread = useThreadRuntime();
  const cache = useQueryClient();
  const commands = useVoiceCommands(conversationId);
  const running = useAuiState((s) => s.thread.isRunning);
  const { pending } = usePermissions();
  const inFront = useIsActiveComposer(composer);
  const unclaimed = useVoiceUnclaimed(composer);
  const owns = useOwnsVoice(composer);
  /** The permission request the call has put in front of you — read out, or at least on screen
   *  while the call was on. "Allow" answers that one and no other. */
  const announced = useRef("");

  /** Read when words land, not when the machine was made. */
  const live = useRef({ conversationId, running });
  live.current = { conversationId, running };

  const call = useMemo(() => {
    const made: Call = new Call({
      openEar: (events) => openEar(events, { endMs: PAUSES[voicePrefs().pause].ms }),
      transcribe: (audio, signal) => transcribe(audio, live.current.conversationId, signal).then((heard) => heard.text),
      situation: () => {
        const now = commands.situation();
        return { ...now, permission: now.permission && commands.asking()?.id === announced.current };
      },
      run: (command) => commands.run(command, (text) => made.tell(text)),
      send: (text) => {
        const { conversationId: here, running: busy } = live.current;
        // He is waiting on a question: what you say next is its answer, not a message beside it.
        if (commands.answerable()) {
          commands.answer(text);
          return;
        }
        const asMessage = () => {
          markSpoken();
          thread.append({ role: "user", content: [{ type: "text", text }] });
        };
        if (!busy || !here) {
          asMessage();
          return;
        }
        // Working: the words go to the turn he is on. One that ended a moment ago takes them
        // as the next message instead, which is what was meant. One still running that would
        // not take them does *not*: a message sent through the runtime starts by aborting the
        // turn in flight, so the words are kept for you instead, as `steerFromComposer` does.
        void steerTurn(here, text).then((steered) => {
          if (steered) void cache.invalidateQueries({ queryKey: keys.steers(here) });
          else if (!thread.getState().isRunning) asMessage();
          else {
            const draft = composer.getState().text;
            composer.setText(draft.trim() ? `${draft.trimEnd()} ${text}` : text);
            made.tell("He didn't take that — it's kept in the box for when you type.");
          }
        });
      },
      keep: (text) => {
        const draft = composer.getState().text;
        composer.setText(draft.trim() ? `${draft.trimEnd()} ${text}` : text);
      },
      speak: (text, signal) => say(text, voicePrefs().voice, signal),
      interruptible: () => voicePrefs().interrupt,
      ended: () => setVoiceMode(false),
    });
    return made;
  }, [cache, commands, composer, thread]);

  // A call with no chat — the mode was turned on by `/voice`, or its chat went away — is taken
  // by the chat in front. Having it, this chat keeps it until it unmounts, wherever focus goes.
  useEffect(() => {
    if (unclaimed && inFront) claimVoice(composer);
  }, [unclaimed, inFront, composer]);
  useEffect(() => () => releaseVoice(composer), [composer]);
  useEffect(() => {
    if (owns) call.start();
    else call.end();
  }, [owns, call]);
  useEffect(() => () => call.dispose(), [call]);

  const state = useSyncExternalStore(call.subscribe, call.getState, call.getState);
  const on = state.phase === "on";

  // Esc drops the words about to go, or stops his voice — before anything else hears the key.
  useEffect(() => {
    if (!on) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing) return;
      if (!call.escape()) return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener("keydown", onKey, { capture: true });
    return () => window.removeEventListener("keydown", onKey, { capture: true });
  }, [on, call]);

  // His reply, read back when the turn ends. Only a turn seen running during the call: one that
  // finished before it started is not news.
  const sawRunning = useRef(false);
  const lastRead = useRef("");
  useEffect(() => {
    if (!on) {
      sawRunning.current = false;
      return;
    }
    if (running) {
      sawRunning.current = true;
      return;
    }
    if (!sawRunning.current) return;
    sawRunning.current = false;
    if (!voicePrefs().speak) return;
    const last = thread.getState().messages.at(-1);
    if (!last || last.role !== "assistant" || last.id === lastRead.current) return;
    lastRead.current = last.id;
    call.say(spokenReply(finalAnswer(last.content)));
  }, [on, running, call, thread]);

  // What he is asking to be allowed, read out — the turn is stopped on it, and nobody may be
  // looking at the screen.
  const asking = pending[0];
  useEffect(() => {
    if (!on || !asking || asking.id === announced.current) return;
    announced.current = asking.id;
    if (!voicePrefs().speak) return;
    call.say(permissionAloud(asking));
  }, [on, asking, call]);

  // And his question, with its answers numbered so one can be said back.
  const question = commands.answerable();
  const lastQuestion = useRef("");
  useEffect(() => {
    if (!on || !question || question.id === lastQuestion.current) return;
    lastQuestion.current = question.id;
    if (!voicePrefs().speak) return;
    const asked = question.questions[0];
    if (!asked) return;
    const options = asked.multiple ? [] : asked.options.map((one, index) => `Option ${index + 1}: ${one.label}.`);
    call.say(
      [asked.question, ...options, options.length ? "Say the option, or your own answer." : ""].filter(Boolean).join(" "),
    );
  }, [on, question, call]);

  return <CallContext.Provider value={call}>{children}</CallContext.Provider>;
};

const OFF: CallState = { phase: "off", note: null };
const noSubscribe = () => () => {};
const offState = () => OFF;

function useCall(): Call | null {
  return useContext(CallContext);
}

function useCallState(call: Call | null): CallState {
  return useSyncExternalStore(call?.subscribe ?? noSubscribe, call?.getState ?? offState, offState);
}

/** The composer's own contents, or the call's bar while voice mode is on in this chat. */
export const VoiceSwitch: FC<{ conversationId: string; children: ReactNode }> = ({ conversationId, children }) => {
  const call = useCall();
  const state = useCallState(call);
  if (!call || state.phase === "off") return <>{children}</>;
  return <CallBar call={call} state={state} conversationId={conversationId} />;
};

/** What he is asking for, said so it can be answered without looking: the kind of thing, then
 *  the thing itself — a command as written, a path by its last two parts — cut short if long.
 *
 *  What he would delete for good is never cut short: "and more" there is the part to say no to. */
export function permissionAloud(request: PermissionRequest): string {
  if (request.items?.length) {
    const list = request.items.join(". ").replace(/`/g, "");
    return `He wants to delete this for good. ${list}. ${request.note ? `${request.note} ` : ""}Say allow, or deny.`;
  }
  const raw = request.what.trim();
  const what =
    request.kind === "command" || request.kind === "site" || request.kind === "plugin"
      ? raw
      : raw.split("/").filter(Boolean).slice(-2).join(" slash ");
  const short = what.length > 120 ? `${what.slice(0, 120).replace(/\s+\S*$/, "")}, and more` : what;
  return `He wants to ${VERB[request.kind]} ${SUBJECT[request.kind]}${short ? `: ${short}` : ""}. Say allow, or deny.`;
}

/** Turns voice mode on. Beside the mic, which is still push to talk. */
export const VoiceModeButton: FC = () => {
  const call = useCall();
  const composer = useComposerRuntime();
  if (!call) return null;
  return (
    <TooltipIconButton
      tooltip="Voice mode — talk hands-free, and he reads his replies back"
      side="top"
      type="button"
      variant="ghost"
      size="icon"
      aria-label="Turn on voice mode"
      className="aui-composer-voice text-muted-foreground hover:text-foreground size-7 rounded-lg [&_svg]:size-4"
      onClick={() => setVoiceMode(true, composer)}
    >
      <AudioLines />
    </TooltipIconButton>
  );
};

/** Why voice mode ended, when it ended on its own — said where the bar was. */
export const VoiceNote: FC = () => {
  const call = useCall();
  const state = useCallState(call);
  if (!call || state.phase !== "off" || !state.note) return null;
  const error = state.note.tone === "error";
  return (
    <div
      role={error ? "alert" : "status"}
      className={cn(
        "flex min-h-8 items-center gap-2 rounded-lg px-3 py-1.5 text-ui-xs",
        error ? "bg-destructive/10 text-destructive" : "bg-accent/60 text-foreground/85",
      )}
    >
      {error ? <MicOff className="size-3.5 shrink-0" /> : <AudioLines className="size-3.5 shrink-0 opacity-70" />}
      <span className="min-w-0 flex-1">{state.note.text}</span>
      <button
        type="button"
        aria-label="Dismiss"
        className="text-muted-foreground/70 hover:text-foreground shrink-0"
        onClick={() => call.dismissNote()}
      >
        <XIcon className="size-3.5" />
      </button>
    </div>
  );
};

/**
 * The call, where the box was: one line that says whose turn it is, and three things to press.
 *
 * The line answers one question at a time, the most pressing first — what is about to be sent
 * (so it can be stopped), then whether you are being heard, then what he is doing. The buttons
 * are the ones a voice cannot replace: mute (you cannot un-mute by speaking), stop (for when the
 * word is not heard) and the way back to typing.
 */
const CallBar: FC<{ call: Call; state: CallState; conversationId: string }> = ({ call, state, conversationId }) => {
  const thread = useThreadRuntime();
  const running = useAuiState((s) => s.thread.isRunning);
  const speaks = useSyncExternalStore(subscribeVoicePrefs, () => voicePrefs().speak, () => true);

  const opening = state.phase !== "on";
  const on = state.phase === "on" ? state : null;
  const button = "size-8 rounded-lg [&_svg]:size-4";

  return (
    <div
      data-slot="aui_composer-call"
      data-phase={state.phase}
      className="relative flex min-h-[3.75rem] items-center gap-3 overflow-hidden px-4 py-2.5"
    >
      <span className="flex w-6 shrink-0 items-center justify-center" aria-hidden>
        {opening || on?.hearing ? (
          <Loader2 className="text-muted-foreground size-4 animate-spin" />
        ) : on?.muted ? (
          <MicOff className="text-muted-foreground size-4" />
        ) : on?.speaking ? (
          <Volume2 className="text-kith size-4" />
        ) : (
          <Meter talk={call} />
        )}
      </span>

      <div role="status" aria-live="polite" className="min-w-0 flex-1 text-sm">
        <CallLine state={state} running={running} speaks={speaks} />
      </div>

      <div className="flex shrink-0 items-center gap-1">
        {on ? (
          <TooltipIconButton
            tooltip={on.muted ? "Unmute — he can't hear you" : "Mute the mic"}
            side="top"
            type="button"
            variant="ghost"
            size="icon"
            aria-label={on.muted ? "Unmute" : "Mute"}
            aria-pressed={on.muted}
            className={cn(button, on.muted ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground")}
            onClick={() => call.toggleMute()}
          >
            {on.muted ? <MicOff /> : <MicIcon />}
          </TooltipIconButton>
        ) : null}
        {running ? (
          <TooltipIconButton
            tooltip="Stop — ends the turn and loses what it found"
            side="top"
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Stop generating"
            className={cn(button, "text-muted-foreground hover:text-foreground")}
            onClick={() => {
              thread.cancelRun();
              if (conversationId) void stopTurn(conversationId);
            }}
          >
            <Square className="fill-current" />
          </TooltipIconButton>
        ) : null}
        <TooltipIconButton
          tooltip="Back to typing — ends voice mode"
          side="top"
          type="button"
          variant="ghost"
          size="icon"
          aria-label="End voice mode"
          className={cn(button, "text-muted-foreground hover:text-foreground")}
          onClick={() => setVoiceMode(false)}
        >
          <Keyboard />
        </TooltipIconButton>
      </div>

      {/* Drains over exactly the hold, so you can see how long there is to stop the words. */}
      {on?.pending?.until ? (
        <>
          <span
            key={on.pending.until}
            aria-hidden
            className="bg-kith absolute start-0 bottom-0 h-0.5 w-full origin-left"
            style={{ animation: `kith-call-drain ${HOLD_MS}ms linear forwards` }}
          />
          <style>{"@keyframes kith-call-drain { from { transform: scaleX(1) } to { transform: scaleX(0) } }"}</style>
        </>
      ) : null}
    </div>
  );
};

const CallLine: FC<{ state: CallState; running: boolean; speaks: boolean }> = ({ state, running, speaks }) => {
  const hint = "text-muted-foreground/70 text-ui-xs truncate";
  if (state.phase !== "on") return <span className="text-muted-foreground">Opening the mic…</span>;

  if (state.pending) {
    return (
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="text-foreground line-clamp-2">{state.pending.text}</span>
        <span className={hint}>
          {state.talking || state.hearing
            ? "still listening…"
            : running
              ? "steering him · esc or “scratch that” drops it"
              : "sending · esc or “scratch that” drops it"}
        </span>
      </div>
    );
  }
  if (state.note) {
    return <span className={state.note.tone === "error" ? "text-destructive" : "text-foreground/85"}>{state.note.text}</span>;
  }
  if (state.muted) return <span className="text-muted-foreground">Muted — he can’t hear you.</span>;
  if (state.speaking) {
    return (
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="text-foreground/85">He’s speaking</span>
        <span className={hint}>esc stops him</span>
      </div>
    );
  }
  if (state.talking) return <span className="text-foreground">Listening…</span>;
  if (state.hearing) return <span className="text-muted-foreground">Writing down what you said…</span>;
  if (running) {
    return (
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="text-foreground/85">He’s working</span>
        <span className={hint}>talk to steer him · “stop” ends the turn · “queue this …” waits for it</span>
      </div>
    );
  }
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <span className="text-foreground/85">Listening — just talk</span>
      <span className={hint}>
        a pause sends it{speaks ? " · he reads his reply back" : ""} · “voice mode off” ends it
      </span>
    </div>
  );
};
