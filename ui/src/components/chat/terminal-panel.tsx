/**
 * The Terminal tab: every shell open in this chat, and what he left running, one at a time.
 *
 * A strip of them over the one in front, the same strip open files have. Yours are yours — he is
 * not shown them, so a key pasted into one stays there until you send something — and his are
 * here for you to read and to type into, which is how a password he should not see is entered.
 *
 * Which one is in front lives in `lib/terminals`, keyed by the chat tab, because the column mounts
 * only the tab on screen. The shells themselves live in the server.
 */
import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { MessageSquarePlus, Plus } from "lucide-react";
import { Suspense } from "react";

import type { TerminalHandle } from "@/components/chat/terminal-view";
import { useLayout } from "@/components/shell/layout/store";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm";
import { IconButton } from "@/components/ui/icon-button";
import { StripTab } from "@/components/ui/strip-tab";
import { ago, useNow } from "@/hooks/use-now";
import { activeComposer, useCanAttach } from "@/lib/active-composer";
import { useFileHost } from "@/lib/file-panel";
import { homeShort } from "@/components/control-panel/library";
import { lazyScreen } from "@/lib/lazy-screen";
import { keys } from "@/lib/query-keys";
import {
  endSession,
  fetchSessions,
  listed,
  openTerminal,
  useFront,
  useTerminalPanel,
  type Session,
} from "@/lib/terminals";
import { cn } from "@/lib/utils";

/** xterm is a third of a megabyte and most chats never open one. */
const TerminalView = lazyScreen(() => import("@/components/chat/terminal-view").then((module) => module.TerminalView));

/** Bring a session to the front of the chat tab `host`, opening its column on Terminal. */
export function showTerminal(host: string, session: string): void {
  if (!host.startsWith("chat:")) return;
  useTerminalPanel.getState().show(host, session);
  useLayout.getState().attach(host, { surface: "terminal", conversationId: host.slice("chat:".length) });
}

export function TerminalPanel({ conversationId }: { conversationId: string }) {
  const host = useFileHost()?.host ?? "";
  const front = useFront(host).active;
  const show = useTerminalPanel((state) => state.show);
  const confirm = useConfirm();
  const canAttach = useCanAttach();
  const view = useRef<TerminalHandle | null>(null);
  const [error, setError] = useState("");
  const { data: sessions = [], isPending } = useQuery({
    queryKey: keys.terminals(conversationId),
    queryFn: () => fetchSessions(conversationId),
  });
  const active = sessions.find((one) => one.id === front) ?? sessions[sessions.length - 1];

  const open = async () => {
    setError("");
    try {
      const session = await openTerminal(conversationId);
      listed(session);
      show(host, session.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    }
  };

  const end = async (one: Session) => {
    if (one.busy) {
      const sure = await confirm({
        title: one.kind === "process" ? `Stop ${one.name}?` : `Close ${one.name}?`,
        description:
          one.by === "kith" ? "It is still running, and Kith started it. He will see that you stopped it." : "It is still running something, and closing it stops that.",
        code: one.command || undefined,
        confirmLabel: one.kind === "process" ? "Stop" : "Close",
        destructive: true,
      });
      if (!sure) return;
    }
    setError("");
    await endSession(one.id).catch((failure: Error) => setError(failure.message));
  };

  const send = () => {
    const text = view.current?.text() ?? "";
    const composer = activeComposer();
    if (!text || !composer) return;
    const now = composer.getState().text;
    // A fence longer than any in the output, so output that holds one cannot end it early.
    const longest = Math.max(2, ...[...text.matchAll(/`+/g)].map((run) => run[0].length));
    const fence = "`".repeat(longest + 1);
    const block = `${fence}\n${text}\n${fence}\n`;
    composer.setText(now.trim() ? `${now}\n\n${block}` : block);
  };

  return (
    <section aria-label="Terminal" className="flex h-full min-h-0 flex-col">
      {sessions.length ? (
        <div className="border-border flex h-strip shrink-0 items-stretch border-b">
          <div
            role="tablist"
            aria-label="Terminals"
            className="flex min-w-0 items-stretch overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          >
            {sessions.map((one) => (
              <StripTab
                key={one.id}
                selected={one.id === active?.id}
                onSelect={() => show(host, one.id)}
                onClose={() => void end(one)}
                closeLabel={one.kind === "process" && one.alive ? `Stop ${one.name}` : `Close ${one.name}`}
                title={one.command || one.name}
              >
                {one.busy ? (
                  <span role="img" aria-label="running" className="bg-roam size-1.5 shrink-0 rounded-full" />
                ) : null}
                <span className="truncate">{one.name}</span>
              </StripTab>
            ))}
          </div>
          <div className="flex shrink-0 items-center px-1">
            <IconButton size="xs" label="New terminal" onClick={() => void open()}>
              <Plus />
            </IconButton>
          </div>
          <span className="flex-1" />
          <div className="flex shrink-0 items-center px-1.5">
            <IconButton
              size="xs"
              label="Add the selection, or what is on screen, to your message"
              disabled={!canAttach || !active}
              onClick={send}
            >
              <MessageSquarePlus />
            </IconButton>
          </div>
        </div>
      ) : null}

      {error ? <p className="text-destructive shrink-0 px-3.5 py-2 text-ui-sm">{error}</p> : null}

      {active ? (
        <>
          <About session={active} />
          <div className="min-h-0 flex-1">
            <Suspense fallback={null}>
              <TerminalView key={active.id} session={active} handle={view} />
            </Suspense>
          </div>
        </>
      ) : isPending ? null : (
        <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
          <p className="text-muted-foreground max-w-[34ch] text-ui-sm leading-relaxed">
            Nothing open here. A terminal starts in this chat's folder, and stays private to you until you add
            something from it to a message.
          </p>
          <Button size="sm" variant="outline" onClick={() => void open()}>
            New terminal
          </Button>
        </div>
      )}
    </section>
  );
}

/** One line on what cannot be read off the terminal itself: whose it is, for one of his, and what
 *  a background command is and how it stands. Nothing for a shell of your own — its prompt says it. */
function About({ session }: { session: Session }) {
  const now = useNow(30_000);
  if (session.by === "you") return null;
  const state = session.busy
    ? `up ${ago(session.startedAt, now)}`
    : session.stopped
      ? "you stopped it"
      : session.kind === "terminal"
        ? session.alive
          ? ""
          : "ended"
        : session.exitCode === null
          ? "ended"
          : session.exitCode === 0
            ? "finished"
            : `exited ${session.exitCode}`;
  const what = session.kind === "terminal" ? "Kith's terminal. You can type in it too." : session.command;
  return (
    <p className="text-muted-foreground border-border flex h-row shrink-0 items-center gap-3 border-b px-3.5 text-ui-xs">
      <span
        className={cn("min-w-0 flex-1 truncate", session.kind === "process" && "font-mono")}
        title={`${what}\n${homeShort(session.cwd)}`}
      >
        {what}
      </span>
      {state ? (
        <span className={cn("shrink-0", !!session.exitCode && !session.stopped && "text-destructive")}>{state}</span>
      ) : null}
    </p>
  );
}
