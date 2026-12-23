import { useAuiState, useComposerRuntime, useThreadRuntime } from "@assistant-ui/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef } from "react";

import { steerFromComposer } from "@/components/assistant-ui/composer-input/steer";
import { usePermissions } from "@/hooks/use-permissions";
import { answerQuestion, fetchOpenQuestion, type OpenQuestion } from "@/lib/backend/questions";
import { foldNow, steerTurn, stopTurn } from "@/lib/commands";
import { keys } from "@/lib/query-keys";
import type { Situation, VoiceCommand } from "@/lib/voice/commands";
import type { PermissionRequest } from "@/lib/backend";
import { offerVoice, setVoiceMode, windowAction } from "@/lib/voice/mode";

/** What the chat knows about its own moment. The speaker of the words adds the rest. */
export type ChatSituation = Pick<Situation, "running" | "permission" | "options" | "question">;

export interface VoiceCommands {
  situation(): ChatSituation;
  /** Carry a command out. Returns the line to show for it, "" for none. `tell` is for what only
   *  comes back later — a fold takes seconds. */
  run(command: VoiceCommand, tell?: (text: string) => void): string;
  /** The question he is waiting on, when a spoken sentence can be its answer: one question, with
   *  a turn still holding for it. */
  answerable(): OpenQuestion | null;
  /** Answer that question in your own words. */
  answer(text: string): void;
  /** What he is asking to be allowed, first in line — the one "allow" would answer. */
  asking(): PermissionRequest | null;
}

/**
 * The spoken commands, wired to this chat.
 *
 * `lib/voice/commands.ts` decides what a sentence is asking for; this is what each of those
 * things *is* here — which turn "stop" stops, which request "allow" allows. Push to talk and
 * voice mode both hear through it, so a word means the same whichever way it was said.
 *
 * Everything is read at the moment of speaking, through a ref: the object returned is the same
 * for the life of the composer, so the machines that hold it never need rebuilding.
 */
export function useVoiceCommands(conversationId: string): VoiceCommands {
  const composer = useComposerRuntime();
  const thread = useThreadRuntime();
  const cache = useQueryClient();
  const running = useAuiState((s) => s.thread.isRunning);
  const { pending, answer } = usePermissions();
  // The same query `AskPrompt` holds, so this costs no request of its own.
  const { data: open = null } = useQuery({
    queryKey: keys.question(conversationId),
    queryFn: () => fetchOpenQuestion(conversationId),
  });

  const live = useRef({ conversationId, running, pending, answer, open });
  live.current = { conversationId, running, pending, answer, open };

  return useMemo<VoiceCommands>(() => {
    /** One question, single-choice, with the turn that asked it still waiting. */
    const single = () => {
      const { open: question } = live.current;
      if (!question || question.interrupted || question.questions.length !== 1) return null;
      return question;
    };
    const settle = (question: OpenQuestion, reply: { chosen: string[]; text: string; skipped: boolean }[]) => {
      void answerQuestion(question.id, reply);
      // As `AskPrompt` does: gone from the screen now, reconciled by the server's own change.
      cache.setQueryData(keys.question(question.conversationId || live.current.conversationId), null);
    };

    return {
      situation: () => {
        const question = single();
        const first = question?.questions[0];
        return {
          running: live.current.running,
          permission: live.current.pending.length > 0,
          options: first && !first.multiple ? first.options.map((one) => one.label) : [],
          question: Boolean(live.current.open && !live.current.open.interrupted),
        };
      },

      answerable: single,
      asking: () => live.current.pending[0] ?? null,
      answer: (text) => {
        const question = single();
        if (question) settle(question, [{ chosen: [], text, skipped: false }]);
      },

      run: (command, tell) => {
        const { conversationId: here, pending: asking, answer: decide, open: question } = live.current;
        switch (command.kind) {
          case "stop":
            thread.cancelRun();
            if (here) void stopTurn(here);
            return "Stopping.";
          case "fold":
            void foldNow(here)
              .then((result) => tell?.(result.note))
              .catch(() => tell?.("Could not reach Kith to fold."));
            return "Folding…";
          case "allow":
          case "deny": {
            const request = asking[0];
            if (!request) return "He isn't asking for anything.";
            // This once, never "always": a standing permission is worth a click.
            decide(request.id, command.kind === "allow", "session");
            return command.kind === "allow" ? "Allowed." : "Denied.";
          }
          case "option": {
            const one = single();
            const label = one?.questions[0]?.options[command.index]?.label;
            if (!one || !label) return "There's no such option.";
            settle(one, [{ chosen: [label], text: "", skipped: false }]);
            return `Answered: ${label}.`;
          }
          case "skip": {
            if (!question || question.interrupted) return "He isn't asking anything.";
            settle(question, question.questions.map(() => ({ chosen: [], text: "", skipped: true })));
            return "Left to him.";
          }
          case "after":
            if (!here) return "";
            void steerTurn(here, command.text, [], "after").then((queued) => {
              if (queued) void cache.invalidateQueries({ queryKey: keys.steers(here) });
              else tell?.("The turn had ended, so that wasn't queued.");
            });
            return "Queued for after this turn.";
          case "send": {
            // Only push to talk gets here: a call sends its own waiting words.
            const text = composer.getState().text;
            if (live.current.running && here) void steerFromComposer(composer, here, text);
            else composer.send();
            return "";
          }
          case "scratch":
            composer.setText("");
            return "Dropped.";
          case "voiceOn":
            setVoiceMode(true, composer);
            return "";
          case "voiceOff":
            setVoiceMode(false);
            return "";
          case "window":
            // A new chat is where the talking carries on: the call goes with you rather than
            // staying behind in this one. (A tab that is switched away hands it on by itself.)
            if (command.action === "newChat") offerVoice(composer);
            return windowAction(command.action) ? "" : "This window can't do that.";
          case "nothing":
            return command.note;
          // His voice belongs to the call, which answers these itself.
          case "quiet":
          case "repeat":
            return "";
        }
      },
    };
  }, [cache, composer, thread]);
}
