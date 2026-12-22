import { useQuery } from "@tanstack/react-query";
import { Square } from "lucide-react";

import { showTerminal } from "@/components/chat/terminal-panel";
import { useConfirm } from "@/components/ui/confirm";
import { IconButton } from "@/components/ui/icon-button";
import { ago, useNow } from "@/hooks/use-now";
import { useFileHost } from "@/lib/file-panel";
import { keys } from "@/lib/query-keys";
import { endSession } from "@/lib/terminals";
import { cn } from "@/lib/utils";

/**
 * What is running in the background, while it runs.
 *
 * A half-hour test suite used to be invisible: he started it, the turn ended, and the only way to
 * know anything about it was for him to check — which is a whole round at whatever the prompt costs,
 * and 371 of those calls over two days. He finds out now because finishing wakes the conversation.
 * This is so *you* find out without asking either.
 *
 * Scoped to this conversation. Two projects are two chats, and listing every session's work would
 * show you a suite you cannot explain, stop, or take credit for.
 *
 * A row opens what it has printed in the Terminal tab, and Stop ends it. Both used to be his alone,
 * on the reasoning that a process you killed is a turn carrying on against a world that changed
 * under it. He is told now: the next time he looks at it, it says you stopped it.
 */

export interface Task {
  name: string;
  command: string;
  alive: boolean;
  /** The server's own sentence. Kept as the fallback for `startedAt`. */
  for: string;
  /** Unix seconds. What lets the elapsed time be counted here instead of re-fetched. */
  startedAt?: number;
  /** What the Terminal tab calls it. Absent from a server that has no terminals yet. */
  id?: string;
  stopped?: boolean;
}

/** This conversation's processes, from `/api/processes`. Shared with the companion's tab row,
 *  which lights Activity while one is alive, so both read one cache entry. */
export async function fetchProcesses(conversationId: string): Promise<Task[]> {
  const response = await fetch(`/api/processes?conversation=${encodeURIComponent(conversationId)}`);
  if (!response.ok) return [];
  const body = (await response.json()) as { running?: Task[] } | null;
  return body?.running ?? [];
}

export function BackgroundTasks({ conversationId }: { conversationId?: string }) {
  // Starting and finishing both publish a `process` change, so the list appears and empties as it
  // happens rather than on a timer.
  const { data: tasks = [] } = useQuery({
    queryKey: keys.processes(conversationId ?? ""),
    queryFn: () => fetchProcesses(conversationId ?? ""),
  });

  /* The elapsed time is the one thing here that goes stale with nothing having changed, and it
   * used to be why this refetched every thirty seconds — a poll for a *duration*. The server sends
   * `startedAt` now, so the data is pushed and the counting is local. A clock, not a poll: see
   * hooks/use-now.ts. */
  const now = useNow(30_000);
  const host = useFileHost()?.host ?? "";
  const confirm = useConfirm();
  const stop = async (task: Task) => {
    const sure = await confirm({
      title: `Stop ${task.name}?`,
      description: "Kith started it. He will see that you stopped it.",
      code: task.command,
      confirmLabel: "Stop",
      destructive: true,
    });
    if (sure && task.id) await endSession(task.id).catch(() => {});
  };

  if (!tasks.length) return null;

  return (
    // One card, a row per process: a light, the name you gave it, and the command under it with
    // how long it has been up. The same card the design draws for the webapp a turn left running.
    <section
      aria-label="Running in the background"
      className="flex shrink-0 flex-col rounded-[14px] border border-border bg-card"
    >
      {tasks.map((task) => (
        <div
          key={task.name}
          className="flex min-w-0 items-center gap-2.5 border-foreground/7 px-3.5 py-2.5 [&+&]:border-t"
        >
          <span
            aria-hidden
            className={cn(
              "size-[7px] shrink-0 rounded-full",
              task.alive ? "bg-roam" : "bg-muted-foreground/40",
            )}
          />
          <button
            type="button"
            disabled={!task.id || !host}
            onClick={() => task.id && showTerminal(host, task.id)}
            title="Show what it has printed"
            className="focus-visible:ring-ring flex min-w-0 flex-1 flex-col gap-px rounded-sm text-start enabled:cursor-pointer focus-visible:ring-2 focus-visible:outline-none"
          >
            <span className="max-w-full truncate text-ui">{task.name}</span>
            {/* The command, because a name you chose an hour ago is not always enough to say
                what is actually running. */}
            <code className="flex max-w-full gap-[1ch] font-mono text-ui-xs text-muted-foreground/80">
              <span className="truncate">{task.command}</span>
              <span aria-hidden>·</span>
              {task.alive ? (
                <span className="shrink-0">
                  up{" "}
                  {/* `startedAt` when the server sent one, and its own sentence otherwise — a
                      running process from a server that predates the field still reads right. */}
                  <span>{task.startedAt ? ago(task.startedAt, now) : task.for}</span>
                </span>
              ) : (
                <span className="shrink-0">{task.stopped ? "you stopped it" : "done"}</span>
              )}
            </code>
          </button>
          {task.id && task.alive ? (
            <IconButton size="xs" label={`Stop ${task.name}`} onClick={() => void stop(task)}>
              <Square />
            </IconButton>
          ) : null}
        </div>
      ))}
    </section>
  );
}
