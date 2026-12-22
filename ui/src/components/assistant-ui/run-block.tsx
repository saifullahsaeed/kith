import { useState, type FC } from "react";
import { useQuery } from "@tanstack/react-query";
import { PlayIcon, SquareTerminalIcon } from "lucide-react";

import { showTerminal } from "@/components/chat/terminal-panel";
import { useConfirm } from "@/components/ui/confirm";
import { useConversationId } from "@/lib/conversation";
import { useFileHost } from "@/lib/file-panel";
import { keys } from "@/lib/query-keys";
import { fetchSessions, listed, runBlock } from "@/lib/terminals";
import { cn } from "@/lib/utils";

/**
 * Run, on a block of shell commands in a reply.
 *
 * It runs in a terminal of yours beside the chat — the one already at an empty prompt, so a `cd` in
 * one block still holds in the next — and the column opens on it. While it runs, the button says
 * so and goes to that terminal instead.
 *
 * Two kinds are not simply run. One that cannot be undone is shown whole and asked about, because a
 * block can run off the edge of its box and take the part that matters with it. One with a
 * `<blank>` in it is typed and left at the prompt for you to fill in.
 */
export const RunBlock: FC<{ code: string }> = ({ code }) => {
  const conversation = useConversationId();
  const host = useFileHost()?.host ?? "";
  const confirm = useConfirm();
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const { data: sessions = [] } = useQuery({
    queryKey: keys.terminals(conversation),
    queryFn: () => fetchSessions(conversation),
    enabled: !!conversation,
  });
  if (!conversation || !host) return null;
  const here = sessions.find((one) => one.busy && one.by === "you" && one.ran === code);

  const run = async () => {
    if (here) return showTerminal(host, here.id);
    setStarting(true);
    setError("");
    try {
      let answer = await runBlock(conversation, code);
      if (answer.ask !== undefined) {
        const sure = await confirm({
          title: "Run this command?",
          description: `It involves ${answer.ask}, which may not be possible to undo.`,
          code: answer.command,
          confirmLabel: "Run",
          destructive: true,
        });
        if (!sure) return;
        answer = await runBlock(conversation, code, true);
      }
      if (!answer.terminal) return;
      listed(answer.terminal);
      showTerminal(host, answer.terminal.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setStarting(false);
    }
  };

  const Icon = here ? SquareTerminalIcon : PlayIcon;
  return (
    <>
      {error ? <span className="text-destructive me-2 min-w-0 truncate" title={error}>{error}</span> : null}
      <button
        type="button"
        disabled={starting}
        onClick={() => void run()}
        title={here ? "Show it in the terminal" : "Run it in a terminal beside the chat"}
        className={cn(
          "text-muted-foreground hover:bg-accent hover:text-foreground flex h-6 shrink-0 cursor-pointer items-center gap-1.5 rounded-md px-2 transition-colors",
          "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none disabled:opacity-50",
        )}
      >
        <Icon className="size-3" aria-hidden />
        {here ? "Running" : "Run"}
      </button>
    </>
  );
};
