/**
 * The canvas in a reply: the designs a turn produced or showed, under the turn.
 *
 * "Canvas" is what the person and Kith call the board. The name used to belong to the ```html
 * fence, which ran as a live sealed page in the reply; that was retired and this took its place.
 *
 * ── Why this is not the tool result ─────────────────────────────────────────────────────────
 *
 * A design (an old `add_deliverable`'s) also renders as a card in `tool-result.tsx`, and that card was invisible.
 * Tool calls are grouped into a chain and the chain is a closed disclosure — a turn reads
 * "3 tasks · 12 commands · 1 skill · 5 files", one line, shut. So he made eight screens, the app
 * held a live thumbnail of every one of them, and what a person saw was a sentence containing
 * the word "attached".
 *
 * A design is not a tool call worth auditing. It is the output — the reason the turn happened —
 * and it belongs at the level of the answer, next to the prose about it, open. Tool rows stay
 * exactly as they are for everything that genuinely is a step.
 *
 * ── The envelope, which this file got wrong first time ──────────────────────────────────────
 *
 * `part.result` is not what the tool returned; it is `{ok, result}` around it. Reading the outer
 * object made every field `undefined`, the guard rejected every part, and the strip rendered
 * nothing at all — for a week, with no error anywhere. `unwrap` is in `lib/tool-envelope.ts`
 * because this was the second time it happened.
 *
 * ── Why it reads the parts rather than being handed them ────────────────────────────────────
 *
 * The message already holds every call it made, with arguments and results. Anything else — an
 * adapter field, a side channel from the stream — would be a second copy of a fact the transcript
 * already carries, and would be missing on every turn that happened before it was added. Read
 * this way, a conversation from last week shows its designs too.
 */
import { Frame } from "lucide-react";
import { useAuiState } from "@assistant-ui/react";
import { useQuery } from "@tanstack/react-query";

import { DesignView } from "@/components/design/design-view";
import { frameAttribute, readFrame } from "@/lib/design/frame";
import { fetchConversation } from "@/lib/backend";
import { fetchWorkspaceFile } from "@/lib/backend/brain";
import { taskBoard } from "@/lib/design/board";
import { useShowCanvas } from "@/components/design/canvas-panel";
import { adhocOf } from "@/lib/design/canvas-panel";
import { useConversationId } from "@/lib/conversation";
import { looksLikeADesign } from "@/lib/design/detect";
import { keys } from "@/lib/query-keys";
import { unwrap } from "@/lib/tool-envelope";
import { legacyName } from "@/lib/tool-legacy";

interface Made {
  file: string;
  title: string;
  /** Which board it opens: `"chat-<id>"` from today's `show_canvas`, `"task-<id>"` from an older
   *  one or from an `add_deliverable` — the arrangement file those boards always had. */
  board: string;
  /** The design's own project, as the result carried it; null when it did not say. */
  projectId: number | null;
  /** The note he showed it with, if any — the canvas's title. */
  note?: string;
}

/**
 * The project of the conversation a message belongs to — the anchor for a design whose result
 * did not name one. A board writes its arrangement against a project, and a write with no anchor
 * lands at the workspace root as a second copy of the board's file.
 *
 * A cache read only: the pane has already fetched this record, and it is the whole transcript.
 */
export function useConversationProject(): number | null {
  const id = useConversationId();
  const { data } = useQuery({
    queryKey: keys.conversation(id),
    queryFn: () => fetchConversation(id),
    enabled: false,
  });
  return data?.projectId ?? null;
}

/** The card's own width, in px. `w-66` in the class list below, named here because the
 *  thumbnail has to scale to it. */
const CARD_W = 264;

/** How tall a thumbnail is when the design is a wide one, and the most it may grow to.
 *
 *  A phone is more than twice as tall as it is wide, so its true aspect would make one card
 *  taller than the reply it sits in. Capped, which crops the bottom of a long screen — the
 *  same thing the board does, and the right half to keep: a thumbnail is for recognising a
 *  screen, and what identifies one is its top. */
const THUMB_H = 124;
const THUMB_H_MAX = 232;

export function DesignsInTurn() {
  /* One subscription returning one string, for the reason `ActivityRun` gives a few files over:
   * the state selector compares by identity, so building an array here would be a new array
   * every render and therefore a render every render, on a thread that re-renders per streamed
   * chunk.
   *
   * The whole list is stringified once rather than each item joined by a separator. The first
   * version joined with a delimiter and split on it, which is the trick `ActivityRun` uses — but
   * that one joins tool *names*, and these are titles. "Option A — company beside the title"
   * contains the separator, so the split shattered the JSON and `JSON.parse` threw inside a
   * message body, taking the whole conversation down to its error boundary. */
  const packed = useAuiState((state) =>
    JSON.stringify(
      state.message.parts.flatMap((part): Made[] => {
        if (part.type !== "tool-call") return [];
        const { value, failed } = unwrap((part as { result?: unknown }).result);
        if (failed || !value || typeof value !== "object") return [];
        const row = value as Record<string, unknown>;
        // `show_canvas` (and `show_board`, its old name, in older transcripts): the designs he
        // chose to put in front of you, which may have been made in an earlier turn. This is
        // what makes the canvas appear in the reply that says "have a look", not only in the one
        // that happened to write the files. Since 2026-12-06 it is `design` with `show`, read
        // back as `show_canvas` by `legacyName`.
        const tool = legacyName(part.toolName, part.args);
        if (tool === "show_canvas" || tool === "show_board") {
          const args = (part as { args?: { id?: unknown; note?: unknown } }).args;
          // Today's result names its board. An older one was about a task, named by `args.id`,
          // and its board is that task's — the same file it always was.
          const taskId = Number(args?.id);
          const board =
            typeof row.board === "string" && row.board
              ? row.board
              : args?.id != null && Number.isFinite(taskId)
                ? taskBoard(taskId)
                : "";
          if (row.shown !== true || !board || !Array.isArray(row.designs)) return [];
          const projectId = typeof row.project_id === "number" ? row.project_id : null;
          const note = typeof args?.note === "string" && args.note ? args.note : undefined;
          return row.designs.flatMap((one: unknown) => {
            const design = one as { file?: unknown; title?: unknown };
            if (typeof design.file !== "string" || !looksLikeADesign("file", design.file)) return [];
            return [{ file: design.file, title: String(design.title ?? design.file), board, projectId, note }];
          });
        }
        // A design attached to a task, from before tasks were removed. Still read, so an old
        // conversation shows the designs it made.
        if (part.toolName !== "add_deliverable") return [];
        const kind = row.kind;
        const content = row.content;
        const taskId = row.task_id;
        if (typeof kind !== "string" || typeof content !== "string") return [];
        if (typeof taskId !== "number" || !looksLikeADesign(kind, content)) return [];
        // A deliverable knew its own project, so a thumbnail can resolve a design's assets and
        // its system without asking anything else where it lives.
        const projectId = typeof row.project_id === "number" ? row.project_id : null;
        return [{ file: content, title: String(row.title ?? content), board: taskBoard(taskId), projectId }];
      }),
    ),
  );

  // Guarded, because a parse that throws here throws inside the message body — the failure mode
  // the first version actually had.
  let made: Made[] = [];
  try {
    made = JSON.parse(packed) as Made[];
  } catch {
    made = [];
  }
  // Attached and then shown in the same turn is one design, not two.
  made = made.filter((one, at) => made.findIndex((other) => other.file === one.file) === at);
  if (!made.length) return null;

  return <Strip made={made} />;
}

/** The canvas, as it sits in a reply: the designs, and the way onto the full canvas.
 *
 *  This is the place the ```html canvas used to occupy — at the level of the answer, open, next
 *  to the prose about it. A turn that touched more than one board — only an old one could, with
 *  designs on several tasks — gets one button per board. */
function Strip({ made }: { made: Made[] }) {
  // Beside the chat, in its column — see `canvas-panel.tsx`.
  const show = useShowCanvas();
  const fallback = useConversationProject();
  const boards = made.filter((one, at) => made.findIndex((other) => other.board === one.board) === at);
  /** Open a board with every design this turn put on it. */
  const open = (board: string) => {
    const on = made.filter((one) => one.board === board);
    show(
      adhocOf({
        board,
        projectId: on.find((one) => one.projectId != null)?.projectId ?? fallback,
        title: on.find((one) => one.note)?.note,
        designs: on.map(({ file, title }) => ({ file, title })),
      }),
    );
  };

  return (
    <div className="mt-3 flex flex-col gap-2 rounded-2xl bg-muted/20 p-3 ring-1 ring-border/50">
      <div className="flex items-center gap-2">
        <div className="flex items-center gap-1.5 text-ui-xs font-medium tracking-wide text-muted-foreground uppercase">
          <Frame className="size-3.5" />
          Canvas · {made.length} design{made.length === 1 ? "" : "s"}
        </div>
        <div className="ms-auto flex gap-1.5">
          {boards.map((one) => (
            <button
              key={one.board}
              type="button"
              onClick={() => open(one.board)}
              className="rounded-lg px-2 py-1 text-ui-xs font-medium ring-1 ring-border/60 transition-colors hover:bg-accent"
            >
              {boards.length > 1 ? `Open canvas · ${one.board.replace(/^task-/, "task ").replace(/^chat-.*/, "this chat")}` : "Open canvas"}
            </button>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        {made.map((one) => (
          <Thumb key={one.file} made={one} onOpen={() => open(one.board)} />
        ))}
      </div>
    </div>
  );
}

function Thumb({ made, onOpen }: { made: Made; onOpen: () => void }) {
  const file = useQuery({
    queryKey: ["design", made.file, made.projectId],
    queryFn: () => fetchWorkspaceFile(made.file, made.projectId),
  });

  const frame = readFrame(frameAttribute(file.data?.content ?? ""));
  const box = Math.min(
    THUMB_H_MAX,
    Math.max(THUMB_H, Math.round(CARD_W * (frame.height / frame.width))),
  );

  return (
    <button
      type="button"
      onClick={onOpen}
      title={`${made.title} — open the canvas`}
      className="group w-66 overflow-hidden rounded-xl text-start ring-1 ring-border/60 transition-shadow hover:shadow-md"
    >
      <div className="relative overflow-hidden bg-muted/30" style={{ height: box }}>
        {file.data?.content ? (
          // Inert. This is a picture of the design; the click belongs to the button around it.
          //
          // Scaled from the design's *own* width. It used to be a constant 1200, so anything
          // not authored at that width was wrong in the one place these are actually looked
          // at: a 390-wide phone drew at 86px and sat crammed against the left edge of a
          // 264px card with the rest of it empty.
          <div
            className="pointer-events-none origin-top-left"
            style={{ transform: `scale(${CARD_W / frame.width})`, width: frame.width }}
          >
            <DesignView html={file.data.content} projectId={made.projectId} />
          </div>
        ) : (
          <div className="flex h-full items-center justify-center px-3 text-center text-ui-xs text-muted-foreground">
            {file.isError
              ? (file.error instanceof Error ? file.error.message : "couldn't read it")
              : "…"}
          </div>
        )}
        <span className="absolute inset-0 flex items-center justify-center bg-background/70 text-xs font-medium opacity-0 transition-opacity group-hover:opacity-100">
          Open canvas
        </span>
      </div>
      <div className="truncate px-2.5 py-1.5 text-ui-xs font-medium">{made.title}</div>
    </button>
  );
}
