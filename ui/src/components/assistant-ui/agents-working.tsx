import { useAuiState } from "@assistant-ui/react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight } from "lucide-react";

import { AgentDot } from "@/components/chat/agent-tree";
import { fetchAgentTree } from "@/lib/backend";
import { summarizeAgents, useAgentTree } from "@/lib/agents";
import { keys } from "@/lib/query-keys";

/** How many agents under a conversation are still going, and the line that says so. */
export function workingLine(sum: Pick<ReturnType<typeof summarizeAgents>, "working" | "queued" | "waiting" | "asking">) {
  const busy = sum.working + sum.queued + sum.waiting + sum.asking;
  if (!busy) return "";
  return `${busy} ${busy === 1 ? "agent" : "agents"} working`;
}

/**
 * Said above the composer when no turn is running here but agents this conversation started are.
 *
 * He used to hold his turn open for as long as an agent worked, so "Kith working" stood for "his
 * agents are". He ends the turn now and their next report starts his next one — which leaves a
 * chat that reads as finished while work is going on under it. This is the line that says it is
 * not finished, from the agent tree itself rather than from a turn kept alive to say so.
 *
 * Nothing while a turn is running: the turn says it. Nothing with no agent busy.
 */
export function AgentsWorking({ conversationId }: { conversationId: string }) {
  const running = useAuiState((s) => s.thread.isRunning);
  const { data: tree } = useQuery({
    queryKey: keys.agentTree(conversationId),
    queryFn: () => fetchAgentTree(conversationId),
    enabled: Boolean(conversationId),
  });
  const line = workingLine(summarizeAgents(tree?.agents ?? []));
  if (running || !line || !tree) return null;
  return (
    <button
      type="button"
      onClick={() => useAgentTree.getState().show(tree.root || conversationId)}
      className="border-border text-muted-foreground hover:text-foreground flex min-w-0 cursor-pointer items-center gap-2.5 rounded-xl border border-dashed px-3 py-2 text-left text-xs transition-colors"
    >
      <AgentDot look="live" />
      <span className="text-foreground/80 shrink-0">{line}</span>
      <span className="min-w-0 flex-1 truncate">he picks this up when they report</span>
      <span className="flex shrink-0 items-center gap-0.5">
        Agent map
        <ArrowUpRight className="size-3" aria-hidden />
      </span>
    </button>
  );
}
