/**
 * The words on the board: row titles and stickies.
 *
 * A `title1` note names a row ("1 · Getting in") as one bold 72px line. A sticky is a coloured
 * card, Kith's reasons at the end of a row or his own (double-click empty canvas, marked as his).
 * Both are board content, sized in board px and scaled with the board like the artboards, so a
 * title is as big beside a frame at any zoom, until a whole round is in view: then a title is held
 * at a size he can read, standing on the line it stood on, because it is what he finds a row by.
 *
 * The sizes a note takes up are the server's (`canvas_layout.STICKY_SIZE`, `TITLE_SIZE`): what a
 * frame is placed to clear, and what fitting the page has to show.
 */
import { useEffect, useRef, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";

import type { CanvasNote, StickyFill } from "@/lib/canvas/api";
import type { Box, Point } from "@/lib/canvas/geometry";
import { cn } from "@/lib/utils";

export const STICKY = { w: 240, h: 200 } as const;
export const TITLE = { w: 600, h: 120 } as const;

/** A title's type in board px, and the smallest it is drawn on screen. */
const TITLE_TYPE = 72;
const TITLE_LEAST = 12;

/** Paper colours: a sticky is the same card in either theme. */
const FILLS: Record<StickyFill, string> = {
  gray: "bg-neutral-200",
  red: "bg-red-100",
  orange: "bg-orange-100",
  green: "bg-green-100",
  teal: "bg-teal-100",
  blue: "bg-blue-100",
  purple: "bg-purple-100",
  pink: "bg-pink-100",
};

/** The room a note takes on the board. */
export function noteBox(note: CanvasNote): Box {
  const size = note.kind === "title1" ? TITLE : STICKY;
  return { x: note.x, y: note.y, w: note.w ?? size.w, h: size.h };
}

export interface CanvasNotesProps {
  notes: [string, CanvasNote][];
  zoom: number;
  /** Where a drag has notes, until the move is saved. */
  at: Record<string, Point>;
  /** The sticky being written: an id, or "" for the new one at `draft`. */
  editing: string | null;
  /** His new sticky: where, and once written, what it says until the canvas has it. */
  draft: (Point & { text?: string }) | null;
  onPointerDown: (event: ReactPointerEvent, id: string) => void;
  onEdit: (id: string) => void;
  /** `id` null for the new sticky. */
  onCommit: (id: string | null, text: string) => void;
  onCancel: () => void;
}

export function CanvasNotes({ notes, zoom, at, editing, draft, onPointerDown, onEdit, onCommit, onCancel }: CanvasNotesProps) {
  return (
    <>
      {notes.map(([id, note]) => {
        const where = at[id] ?? note;
        if (note.kind === "title1") {
          const scale = Math.max(zoom, TITLE_LEAST / TITLE_TYPE);
          const top = (where.y + TITLE_TYPE) * zoom - TITLE_TYPE * scale;
          return (
            <div
              key={id}
              data-note={id}
              onPointerDown={(event) => onPointerDown(event, id)}
              className="text-foreground absolute origin-top-left text-7xl leading-none font-bold whitespace-nowrap"
              style={{ left: where.x * zoom, top, transform: `scale(${scale})` }}
            >
              {note.text}
            </div>
          );
        }
        return (
          <Sticky
            key={id}
            id={id}
            note={note}
            at={where}
            zoom={zoom}
            editing={editing === id}
            onPointerDown={onPointerDown}
            onEdit={onEdit}
            onCommit={(text) => onCommit(id, text)}
            onCancel={onCancel}
          />
        );
      })}
      {draft ? (
        <Sticky
          id=""
          note={{ x: draft.x, y: draft.y, text: draft.text ?? "", by: "you" }}
          at={draft}
          zoom={zoom}
          editing={editing === ""}
          onCommit={(text) => onCommit(null, text)}
          onCancel={onCancel}
        />
      ) : null}
    </>
  );
}

function Sticky({
  id,
  note,
  at,
  zoom,
  editing,
  onPointerDown,
  onEdit,
  onCommit,
  onCancel,
}: {
  id: string;
  note: CanvasNote;
  at: Point;
  zoom: number;
  editing: boolean;
  onPointerDown?: (event: ReactPointerEvent, id: string) => void;
  onEdit?: (id: string) => void;
  onCommit: (text: string) => void;
  onCancel: () => void;
}) {
  const field = useRef<HTMLTextAreaElement | null>(null);
  // Escape cancels; the blur that follows as the field goes must not save what was cancelled.
  const cancelled = useRef(false);
  useEffect(() => {
    if (!editing) return;
    cancelled.current = false;
    field.current?.focus();
  }, [editing]);

  const keys = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // His Escape is for the note, not the column's full width behind it.
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      cancelled.current = true;
      onCancel();
    } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      field.current?.blur();
    }
  };

  return (
    <div
      data-note={id || "new"}
      onPointerDown={editing ? (event) => event.stopPropagation() : (event) => onPointerDown?.(event, id)}
      onDoubleClick={(event) => {
        event.stopPropagation();
        if (!editing) onEdit?.(id);
      }}
      className={cn(
        "absolute flex origin-top-left flex-col rounded-md p-5 text-xl leading-snug text-neutral-900 shadow-sm",
        FILLS[note.fill ?? "gray"],
      )}
      style={{ left: at.x * zoom, top: at.y * zoom, width: note.w ?? STICKY.w, minHeight: STICKY.h, transform: `scale(${zoom})` }}
    >
      {editing ? (
        <textarea
          ref={field}
          defaultValue={note.text}
          aria-label="Sticky note"
          onKeyDown={keys}
          onBlur={(event) => {
            if (!cancelled.current) onCommit(event.currentTarget.value.trim());
          }}
          className="min-h-32 w-full flex-1 resize-none bg-transparent outline-none placeholder:text-neutral-500"
          placeholder="Write a note"
        />
      ) : (
        <p className="flex-1 break-words whitespace-pre-wrap">{note.text}</p>
      )}
      {note.by === "you" ? <span className="mt-3 self-end text-sm text-neutral-500">You</span> : null}
    </div>
  );
}
