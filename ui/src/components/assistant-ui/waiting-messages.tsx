import { useAuiState, useComposerRuntime } from "@assistant-ui/react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, Clock3, CornerDownRight, Paperclip, XIcon } from "lucide-react";

import { fetchWaiting, moveSteer, withdrawSteer, withdrawSteers, type Waiting, type When } from "@/lib/commands";
import { harnessSummary, isHarnessLine } from "@/lib/harness-lines";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/**
 * Everything you have said that nothing has taken yet, and what you can still do about each.
 *
 * Two kinds of message wait, and they used to wait in two places drawn two ways. ⏎ during a turn
 * steers: the words reach the model at its next step. ⌘⏎ queues: they go as a message of their
 * own once the turn is over. The steers were rows here, read from the server; the queued one was a
 * card inside the composer, held in this window — a single slot for the whole app, so a second
 * ⌘⏎ replaced the first without a word.
 *
 * And the choice was final the moment the key was pressed. A new request typed with ⏎ went into
 * the turn that was busy answering the last one, which then reported on only one of them, and
 * there was nothing to press to say "not that turn, the next one". (A round can take a steer
 * within seconds, so the row's button is a second chance, not a guarantee — ⌘⏎ is the sure way.)
 *
 * So it is one list, in the order things will happen — what goes at his next step, then what goes
 * after this turn, one turn each — and every row can be moved to the other kind, taken back to
 * edit, or dropped, on its own.
 *
 * **Held.** When nothing is running, what was queued is still here: a Stop or a failed turn holds
 * the queue rather than starting it on top of work you just called off. "Send" lets one go.
 */
export function WaitingMessages({ conversationId }: { conversationId: string }) {
  const cache = useQueryClient();
  const composer = useComposerRuntime();
  const running = useAuiState((s) => s.thread.isRunning);
  const key = keys.steers(conversationId);
  const { data: waiting = [] } = useQuery({
    queryKey: key,
    queryFn: () => fetchWaiting(conversationId),
    enabled: Boolean(conversationId),
  });

  if (waiting.length === 0) return null;
  const { woken, rows } = arrange(waiting, running);

  /** Changed on screen before the round trip: a decision already made should not sit there
   *  looking undecided, and the refetch after it puts right anything the server saw differently. */
  const settle = async (edit: (now: Waiting[]) => Waiting[], act: () => Promise<unknown>) => {
    cache.setQueryData<Waiting[]>(key, (now = []) => edit(now));
    await act().catch(() => {});
    void cache.invalidateQueries({ queryKey: key });
  };

  const drop = (id: string) =>
    settle(
      (now) => now.filter((one) => one.id !== id),
      () => withdrawSteer(conversationId, id),
    );

  const move = (id: string, when: When) =>
    settle(
      // With nothing running, "now" sends it: it leaves the list rather than changing kind.
      (now) =>
        when === "now" && !running
          ? now.filter((one) => one.id !== id)
          : now.map((one) => (one.id === id ? { ...one, when } : one)),
      () => moveSteer(conversationId, id, when),
    );

  /** Take it back and put the words where you can change them. */
  const edit = async (row: Waiting) => {
    await drop(row.id);
    const now = composer.getState().text;
    composer.setText(now.trim() ? `${now}\n\n${row.text}` : row.text);
  };

  const dropAll = () => settle(() => [], () => withdrawSteers(conversationId));

  const button = "text-muted-foreground hover:text-foreground shrink-0 rounded-md px-2 py-0.5 transition-colors";

  return (
    <div className="flex flex-col gap-1.5">
      {/* A reminder or a finished job that arrives while he is working joins the same list. It is
          not yours, so it is not quoted as your words or offered for editing — it gets a quiet
          line of its own. See `lib/harness-lines`. */}
      {woken.map(({ id, text }) => (
        <div
          key={id}
          className="border-border text-muted-foreground flex min-w-0 items-center gap-2.5 rounded-xl border border-dashed px-3 py-2 text-xs"
        >
          <BellRing className="text-kith/80 size-3.5 shrink-0" aria-hidden />
          <span className="text-foreground/80 min-w-0 flex-1 truncate">{harnessSummary(text).headline}</span>
          <span className="shrink-0">reaches him at his next step</span>
        </div>
      ))}
      {rows.length ? (
        <section
          aria-label="Waiting messages"
          className="border-border bg-card divide-border/60 flex min-w-0 flex-col divide-y rounded-xl border text-xs"
        >
          {rows.length > 2 ? (
            <div className="text-muted-foreground flex items-center px-3 py-1.5">
              <span className="flex-1">{rows.length} waiting</span>
              <button type="button" onClick={() => void dropAll()} className={button}>
                Take all back
              </button>
            </div>
          ) : null}
          {rows.map(({ item, label, action }) => {
            const next = item.when === "now";
            return (
              <div key={item.id} data-when={item.when} className="flex min-w-0 items-center gap-2.5 px-3 py-2">
                {next ? (
                  <CornerDownRight className="text-kith size-3.5 shrink-0" aria-hidden />
                ) : (
                  <Clock3 className="text-muted-foreground size-3.5 shrink-0" aria-hidden />
                )}
                <span className={cn("w-[6.5rem] shrink-0", next ? "text-kith/85" : "text-muted-foreground")}>
                  {label}
                </span>
                <span className="text-foreground min-w-0 flex-1 truncate" title={item.text || item.attached.join(", ")}>
                  {item.text || null}
                  {item.attached.length ? (
                    <span className="text-muted-foreground">
                      {item.text ? " · " : null}
                      <Paperclip className="mb-px inline size-3" aria-hidden /> {item.attached.join(", ")}
                    </span>
                  ) : null}
                </span>
                <button
                  type="button"
                  title={action.title}
                  onClick={() => void move(item.id, action.to)}
                  className={cn(button, action.primary && "text-kith hover:text-kith/80 font-medium")}
                >
                  {action.label}
                </button>
                {/* Edit puts the words back, and the words are all this window still has: the
                    pictures went to the server as they were said. Offered only when it can give
                    back everything it takes. */}
                {item.attached.length === 0 ? (
                  <button type="button" onClick={() => void edit(item)} className={button}>
                    Edit
                  </button>
                ) : null}
                <button
                  type="button"
                  aria-label="Take back"
                  title="Take it back"
                  onClick={() => void drop(item.id)}
                  className={cn(button, "px-1")}
                >
                  <XIcon className="size-3.5" aria-hidden />
                </button>
              </div>
            );
          })}
        </section>
      ) : null}
    </div>
  );
}

export interface Row {
  item: Waiting;
  /** Where it is going, in the words of the person waiting for it. */
  label: string;
  /** The one thing worth pressing to change that. */
  action: { label: string; title: string; to: When; primary: boolean };
}

/**
 * The list in the order things will happen, with each row's label and its one move.
 *
 * Apart from the component so the rules can be read and tested without a runtime: steers first
 * (the next step takes them all), then the queue in the order it was said, each a turn of its own.
 */
export function arrange(waiting: readonly Waiting[], running: boolean): { woken: Waiting[]; rows: Row[] } {
  const woken = waiting.filter((one) => isHarnessLine(one.text));
  const mine = waiting.filter((one) => !isHarnessLine(one.text));
  const next = mine.filter((one) => one.when === "now");
  const later = mine.filter((one) => one.when === "after");
  return {
    woken,
    rows: [
      ...next.map((item) => ({
        item,
        label: "Next step",
        action: {
          label: "After this turn",
          title: "Hold it until he has finished this turn, then send it as its own message",
          to: "after" as const,
          primary: false,
        },
      })),
      ...later.map((item, at) =>
        running
          ? {
              item,
              label: at === 0 ? "After this turn" : "Then",
              action: {
                label: "Send now",
                title: "Send it into the turn he is running, at his next step",
                to: "now" as const,
                primary: false,
              },
            }
          : {
              item,
              label: "Held",
              action: {
                label: "Send",
                title: "Nothing is running — send it now",
                to: "now" as const,
                // Only the first: sending three at once is three turns racing in one chat.
                primary: at === 0,
              },
            },
      ),
    ],
  };
}
