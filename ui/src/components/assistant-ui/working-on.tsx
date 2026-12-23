import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, ListChecks, Minus } from "lucide-react";

import { useState } from "react";

import { fetchLiveTurns } from "@/lib/backend";
import { AGENT_DOT, type AgentLook } from "@/lib/agents";
import { useOpenConversation } from "@/lib/open-conversation";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/** How many rows show without asking — tasks, plus the steps of the ones not finished. Past
 *  this the card folds to one line, because it sits above the composer and every row it takes
 *  is a row of the reply it is no longer showing. */
const INLINE_ROWS = 6;

/** How often the list is asked for while a turn runs. The `task` change says when it moved;
 *  this is the fallback for a stream that dropped one. */
const POLL_WHILE_LIVE = 4_000;

/** `not_done` and `needs_you` are the two ways a step ends without being done: it will not be, or it
 *  waits on you. Neither is ever drawn or counted as done. */
export type TaskStatus = "todo" | "doing" | "done" | "not_done" | "needs_you";

/** Where a linked agent is, as `GET /api/chat/<id>/working-on` says it. `not_started` is a name
 *  with no agent behind it yet. */
export type LinkedAgentState =
  | "working"
  | "asking"
  | "queued"
  | "waiting"
  | "reported"
  | "stopped"
  | "closed"
  | "not_started";

export interface LinkedAgent {
  name: string;
  /** The agent's own conversation, or null while no agent of that name exists. */
  id: string | null;
  state: LinkedAgentState;
}

export interface TaskStep {
  id: string;
  text: string;
  status: TaskStatus;
  /** Why it was not done, or the question it waits on. */
  why?: string;
  agent?: LinkedAgent;
}

export interface ConversationTask {
  id: string;
  title: string;
  status: TaskStatus;
  why?: string;
  agent?: LinkedAgent;
  steps: TaskStep[];
}

const STATUSES: readonly TaskStatus[] = ["todo", "doing", "done", "not_done", "needs_you"];
const status = (value: unknown): TaskStatus =>
  STATUSES.includes(value as TaskStatus) ? (value as TaskStatus) : "todo";

/** The words an ending came with, under whichever name the server keeps them. */
const whyOf = (raw: Record<string, unknown>): string | undefined => {
  const words = raw.status === "not_done" ? raw.reason : raw.status === "needs_you" ? raw.question : undefined;
  return typeof words === "string" && words ? words : undefined;
};

/** Still to be worked on, as opposed to ended one way or another. */
const isOpen = (one: { status: TaskStatus }) => one.status === "todo" || one.status === "doing";

function agentOf(value: unknown): LinkedAgent | undefined {
  if (!value || typeof value !== "object") return undefined;
  const raw = value as Record<string, unknown>;
  if (typeof raw.name !== "string" || !raw.name) return undefined;
  return {
    name: raw.name,
    id: typeof raw.id === "string" && raw.id ? raw.id : null,
    state: (typeof raw.state === "string" && raw.state in AGENT_LOOK ? raw.state : "not_started") as LinkedAgentState,
  };
}

/**
 * This conversation's task list — every task, each with its steps. `[]` when it has none.
 *
 * Read defensively: a row the server sends half-formed is drawn with what it has rather than
 * taking the card (and the composer under it) down.
 */
export async function fetchTaskList(conversationId: string): Promise<ConversationTask[]> {
  const response = await fetch(`/api/chat/${conversationId}/working-on`);
  if (!response.ok) return [];
  const body = (await response.json().catch(() => null)) as { tasks?: unknown } | null;
  if (!body || !Array.isArray(body.tasks)) return [];
  return body.tasks
    .filter((one): one is Record<string, unknown> => Boolean(one) && typeof one === "object")
    .map((task) => ({
      id: String(task.id ?? ""),
      title: String(task.title ?? ""),
      status: status(task.status),
      why: whyOf(task),
      agent: agentOf(task.agent),
      steps: (Array.isArray(task.steps) ? task.steps : [])
        .filter((one): one is Record<string, unknown> => Boolean(one) && typeof one === "object")
        .map((step) => ({
          id: String(step.id ?? ""),
          text: String(step.text ?? ""),
          status: status(step.status),
          why: whyOf(step),
          agent: agentOf(step.agent),
        })),
    }));
}

/**
 * The conversation's task list, pinned above the composer.
 *
 * The project board is gone: a conversation keeps its own list now — tasks, each with a
 * checklist of steps — the way other coding agents do, written with his `tasks` tool. This is
 * that list, where you are already looking, rather than one screen away in a control panel.
 *
 * Pinned in the thread rather than in the Activity column because the list belongs to the
 * conversation on screen: a tab showing one of its agents shows that agent's list, which the
 * column (bound to the tab's root conversation) could never do.
 *
 * A task or a step can be handed to an agent, and that agent's state rides beside it as a chip
 * that opens its conversation.
 *
 * Refreshed by the `task` change for this conversation, and polled while a turn runs in case the
 * stream dropped one. Draws nothing when there is no list.
 */
export function TaskList({ conversationId }: { conversationId: string }) {
  const { data: live = [] } = useQuery({
    queryKey: keys.liveTurns(),
    queryFn: fetchLiveTurns,
    enabled: Boolean(conversationId),
  });
  const running = Boolean(conversationId) && live.includes(conversationId);
  const { data: tasks = [] } = useQuery({
    queryKey: keys.workingOn(conversationId),
    queryFn: () => fetchTaskList(conversationId),
    enabled: Boolean(conversationId),
    refetchInterval: running ? POLL_WHILE_LIVE : false,
  });

  /* Whether the list is showing, or `null` for "nobody has said" — then its length decides.
   * Above the early return because it is a hook. Tri-state rather than a boolean seeded from the
   * length, because the seed would be read once and this outlives the list it is showing: a list
   * growing past the fold would otherwise fold under you, mid-read. */
  const [asked, setAsked] = useState<boolean | null>(null);

  if (!tasks.length) return null;

  const done = tasks.filter((task) => task.status === "done").length;
  const rows = tasks.reduce((n, task) => n + 1 + (task.status === "done" ? 0 : task.steps.length), 0);
  /* A finished list folds to its one line. Open, it was three struck-through rows holding a
   * fifth of the window over the reply they produced — a record nobody is reading, in the place
   * the answer should be. "3 of 3 done" says the same thing, and one click opens it. */
  const open = asked ?? (tasks.some(isOpen) && rows <= INLINE_ROWS);

  /* What he is on: the first step in progress, else the first task in progress, else the first
   * thing still open. One line, and the only line that answers the glance. */
  const doing =
    tasks.flatMap((task) => task.steps).find((step) => step.status === "doing")?.text ??
    tasks.find((task) => task.status === "doing")?.title;
  const next =
    doing ??
    tasks.flatMap((task) => (isOpen(task) ? [task.steps.find(isOpen)?.text ?? task.title] : []))[0];

  /* What waits on you, and what was not done: the items that say so themselves, not the task a step
   * passed it up to. While there is work left, a count of the first; once there is none, the line
   * is theirs. */
  const items = tasks.flatMap((task) => (task.why || !task.steps.length ? [task, ...task.steps.filter((one) => one.why)] : task.steps));
  const waiting = items.filter((one) => one.status === "needs_you");
  const undone = items.find((one) => one.status === "not_done");
  const glance = next
    ? `${waiting.length ? `${waiting.length} waiting on you · ` : ""}${doing ? "now" : "next"} · ${next}`
    : waiting[0]
      ? `waiting on you · ${waiting[0].why ?? nameOf(waiting[0])}`
      : undone
        ? `not done · ${nameOf(undone)}`
        : "";

  return (
    <section aria-label="Tasks" className="border-border bg-card flex min-w-0 flex-col rounded-xl border px-3 py-2 text-xs">
      <button
        type="button"
        onClick={() => setAsked(!open)}
        aria-expanded={open}
        aria-label={open ? "Hide the task list" : "Show the task list"}
        className="flex min-w-0 items-center gap-2 text-start"
      >
        <ListChecks className="size-3.5 shrink-0 text-blue-600 dark:text-blue-400" aria-hidden />
        <span className="text-foreground/85 shrink-0 font-medium">Tasks</span>
        <span className="text-muted-foreground shrink-0 tabular-nums">
          {done} of {tasks.length} done
        </span>
        {!open && glance ? (
          <span className="text-muted-foreground min-w-0 flex-1 truncate">· {glance}</span>
        ) : (
          <span className="flex-1" />
        )}
        <ChevronDown
          aria-hidden
          className={cn("text-muted-foreground/80 size-3.5 shrink-0 transition-transform", open && "rotate-180")}
        />
      </button>

      {open ? (
        // Capped even when open: a list of thirty steps would otherwise push the composer off
        // the bottom of the pane, one click after folding stopped it.
        <ol className="mt-2 flex max-h-56 flex-col gap-1.5 overflow-y-auto">
          {tasks.map((task) => (
            <li key={task.id} className="flex min-w-0 flex-col gap-1">
              <Row status={task.status} text={task.title} why={task.why} agent={task.agent} strong />
              {task.steps.length && task.status !== "done" ? (
                <ol className="ms-5 flex flex-col gap-1">
                  {task.steps.map((step) => (
                    <li key={step.id}>
                      <Row status={step.status} text={step.text} why={step.why} agent={step.agent} />
                    </li>
                  ))}
                </ol>
              ) : null}
            </li>
          ))}
        </ol>
      ) : null}
    </section>
  );
}

const nameOf = (one: ConversationTask | TaskStep) => ("title" in one ? one.title : one.text);

function Row({
  status,
  text,
  why,
  agent,
  strong,
}: {
  status: TaskStatus;
  text: string;
  why?: string;
  agent?: LinkedAgent;
  strong?: boolean;
}) {
  return (
    <div className="flex min-w-0 items-start gap-2 leading-[1.45]">
      <Mark status={status} />
      <div className="min-w-0 flex-1">
        <span
          className={
            status === "done" ? "text-muted-foreground/70 line-through" : strong ? "text-foreground" : "text-foreground/80"
          }
        >
          {text}
        </span>
        {why ? (
          <p className="text-muted-foreground">
            {status === "needs_you" ? "Waiting on you" : "Not done"}: {why}
          </p>
        ) : null}
      </div>
      {agent ? <AgentChip agent={agent} /> : null}
    </div>
  );
}

const MARK_WORD: Record<TaskStatus, string> = {
  todo: "to do",
  doing: "in progress",
  done: "done",
  not_done: "not done",
  needs_you: "waiting on you",
};

/** Todo is an empty ring, doing a ring with a breathing dot, done a tick. Not done is a ring with a
 *  bar through it, and waiting on you a still dot in the amber everything that waits on you has. */
function Mark({ status }: { status: TaskStatus }) {
  return (
    <span
      aria-label={MARK_WORD[status]}
      role="img"
      className={cn(
        "mt-[2px] flex size-3.5 shrink-0 items-center justify-center rounded-full border transition-colors",
        status === "done"
          ? "border-roam/40 bg-roam/15 text-roam"
          : status === "doing"
            ? "border-roam"
            : status === "needs_you"
              ? "border-amber-500/70"
              : "border-foreground/25",
      )}
    >
      {status === "done" ? <Check className="size-2.5" strokeWidth={3} /> : null}
      {status === "not_done" ? <Minus className="text-muted-foreground size-2.5" strokeWidth={3} /> : null}
      {status === "needs_you" ? <span className="size-1.5 rounded-full bg-amber-500" /> : null}
      {status === "doing" ? <span className="bg-roam size-1.5 rounded-full animate-[kith-breathe_2.4s_ease-in-out_infinite]" /> : null}
    </span>
  );
}

/** Each state as the dot every agent list already draws, so a chip reads the same as the tree. */
const AGENT_LOOK: Record<LinkedAgentState, AgentLook> = {
  working: "live",
  asking: "asking",
  queued: "queued",
  waiting: "waiting",
  reported: "done",
  stopped: "stopped",
  closed: "closed",
  not_started: "idle",
};

const AGENT_STATE_WORD: Record<LinkedAgentState, string> = {
  working: "working",
  asking: "asking",
  queued: "queued",
  waiting: "waiting",
  reported: "reported",
  stopped: "stopped",
  closed: "closed",
  not_started: "not started",
};

/** The agent a task or step was handed to, and where it is. Opens its conversation when there is
 *  one; an agent not started yet has nothing to open. */
function AgentChip({ agent }: { agent: LinkedAgent }) {
  const open = useOpenConversation();
  const word = AGENT_STATE_WORD[agent.state];
  const body = (
    <>
      <span aria-hidden className={cn("size-1.5 shrink-0 rounded-full", AGENT_DOT[AGENT_LOOK[agent.state]])} />
      <span className="max-w-[9rem] truncate text-teal-700 dark:text-teal-300">{agent.name}</span>
      <span className="text-muted-foreground shrink-0">{word}</span>
    </>
  );
  const chip = "border-border bg-muted/60 flex h-[18px] max-w-[14rem] shrink-0 items-center gap-1 rounded-full border px-1.5 text-ui-xs";
  if (!agent.id) {
    return (
      <span className={chip} title={`No agent called ${agent.name} yet`}>
        {body}
      </span>
    );
  }
  const id = agent.id;
  return (
    <button
      type="button"
      onClick={() => open(id)}
      title={`Open ${agent.name} — ${word}`}
      aria-label={`Open agent ${agent.name}, ${word}`}
      className={cn(chip, "hover:bg-muted hover:text-foreground cursor-pointer transition-colors")}
    >
      {body}
    </button>
  );
}
