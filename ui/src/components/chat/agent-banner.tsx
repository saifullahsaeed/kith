import { Fragment } from "react";
import { useQuery } from "@tanstack/react-query";
import { useAuiState } from "@assistant-ui/react";
import { ChevronRight, Network } from "lucide-react";

import { AgentDot } from "@/components/chat/agent-tree";
import { fetchAgentTree, fetchLiveTurns } from "@/lib/backend";
import { agentLook } from "@/lib/agents";
import { useOpenConversation } from "@/lib/open-conversation";
import { keys } from "@/lib/query-keys";

/**
 * Above an agent's composer: whose agent it is, the way back up, and who hears what you write.
 *
 * You can write to any agent in the tree. A message starts it again if it is idle, a steer reaches
 * it at its next step, and a reply answers the question it is waiting on — and its handler is told
 * each time, so the conductor's picture of its own agent does not go stale. This says so before
 * you type, because writing here is not the same as writing to the conductor.
 *
 * The chain is the server's (`GET …/agents` hands it back with the tree), from the conductor down
 * to this agent, each a link into that conversation. Stop is the composer's own button.
 */
export function AgentBanner({ conversationId, name }: { conversationId: string; name: string }) {
  const open = useOpenConversation();
  const { data } = useQuery({
    queryKey: keys.agentTree(conversationId),
    queryFn: () => fetchAgentTree(conversationId),
    enabled: Boolean(conversationId),
  });
  const { data: live = [] } = useQuery({ queryKey: keys.liveTurns(), queryFn: fetchLiveTurns });
  const streaming = useAuiState((s) => s.thread.isRunning);
  const running = streaming || live.includes(conversationId);

  const chain = data?.chain ?? [];
  const handler = chain.length > 1 ? chain[chain.length - 2]?.name : "";
  const me = chain.at(-1);

  return (
    <div
      role="note"
      aria-label="This conversation is an agent's"
      className="bg-card border-border flex min-h-[3.25rem] w-full items-center gap-3 rounded-2xl border px-3.5 py-2.5"
    >
      <Network className="size-4 shrink-0 text-teal-600 dark:text-teal-400" aria-hidden />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="text-foreground/85 text-ui leading-snug">
          <span className="font-semibold">{name}</span> is an agent of{" "}
          <span className="font-semibold">{handler || "the chat that started it"}</span>. What you write
          here goes to {name} directly, and {handler || "its handler"} is told.
        </p>
        {chain.length ? (
          <nav aria-label="Who it works for" className="flex min-w-0 flex-wrap items-center gap-1 text-ui-sm">
            {chain.map((link, at) => {
              const last = at === chain.length - 1;
              return (
                <Fragment key={link.id}>
                  {at ? <ChevronRight className="text-muted-foreground/60 size-3 shrink-0" aria-hidden /> : null}
                  {last ? (
                    <span aria-current="page" className="text-foreground flex items-center gap-1.5 font-medium">
                      {me ? <AgentDot look={agentLook({ state: me.state, working: running, asking: false })} /> : null}
                      {link.name}
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => open(link.id)}
                      title={`Open ${link.name}`}
                      className="text-muted-foreground hover:text-foreground cursor-pointer underline-offset-2 hover:underline"
                    >
                      {link.name}
                    </button>
                  )}
                </Fragment>
              );
            })}
          </nav>
        ) : null}
      </div>
    </div>
  );
}
