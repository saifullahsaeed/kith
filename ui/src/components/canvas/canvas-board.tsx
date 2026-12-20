/**
 * The board: the artboards and notes of the page in front, on one pannable, zoomable plane.
 *
 * **What you see first.** It opens fitted to the current page, so every artboard and its title
 * is on screen. While he has not moved the view himself it keeps fitting as Kith lays out more
 * artboards, so a canvas filling up frame by frame stays in view; once he pans, zooms or drags,
 * the view is his until he asks to fit again or changes page.
 *
 * **What runs.** Only artboards on or near the view, and at most 12 of them, nearest the middle
 * of the view first, are live pages (`liveFrames`); the rest are placeholders standing in for
 * them. Every live page is a document loading over the origin's six HTTP/1.1 sockets: sixty at
 * fit zoom is the renderer freeze this app has had before.
 *
 * **What he does by hand,** and the one write each makes: a drag saves the new positions once, on
 * release; a double-click on empty canvas starts a sticky, saved when he leaves it; a page
 * frame's height is saved once it rests (`canvas-frame.tsx`). A temporary view (no slug) is
 * read-only: there is nowhere to save it, so a page frame's first rested height, and a page
 * widened to its content, go to its pane instead (`onFound`), which keeps each once and lays the
 * view out again with them. While he has not moved the view, it fits to those too: at most once
 * for a page's width and once for its height, so a carousel resting at a new height every few
 * seconds does not re-zoom it.
 *
 * Zoom is about the pointer (`lib/canvas/geometry.ts`); ⌘/Ctrl + wheel (and a pinch) zooms, a
 * plain wheel or a drag on empty canvas pans. A double-click on an artboard opens it at 1:1
 * (focus, `play-view.tsx`).
 *
 * **What it tells the next message** (`lib/canvas/view.ts`): the artboards on screen, which
 * frames are broken, and the stickies he writes.
 */
import { useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from "react";

import { CanvasFrame, type ReportWhy } from "@/components/canvas/canvas-frame";
import { CanvasNotes, noteBox } from "@/components/canvas/canvas-notes";
import {
  currentPage,
  pageOfItem,
  patchCanvas,
  reportFrame,
  type CanvasData,
  type CanvasIndex,
  type CanvasOp,
  type FrameReport,
} from "@/lib/canvas/api";
import type { Found } from "@/lib/canvas/found";
import { fit, liveFrames, nearViewport, toWorld, viewport, zoomAbout, type Box, type Point, type Size, type View } from "@/lib/canvas/geometry";
import { useCanvas, useCanvasView, type FrameLink, type Picked } from "@/lib/canvas/store";
import { frameErrors, lookingAt, noteWritten } from "@/lib/canvas/view";
import { keys } from "@/lib/query-keys";

/** Artboards within this many view-widths of the view stay live, so a short pan finds them drawn. */
const LIVE_MARGIN = 0.5;
/** A press that moves less than this is a click. */
const DRAG_SLOP = 3;
/** An error report waits this long for the next error, and carries them all. */
const ERROR_QUIET = 300;
/** Where an empty canvas sits before anything is on it. */
const START: View = { x: 48, y: 48, zoom: 0.5 };

export interface CanvasBoardProps {
  host: string;
  /** The saved canvas, or null for a temporary view: nothing on it is saved or reported. */
  slug: string | null;
  version: string;
  index: CanvasIndex;
  /** `{file: version}` for the canvas's folder; null for a view whose pages carry no versions. */
  files: Record<string, string> | null;
  base: string | null;
  /** Bumped to fit the page again. */
  fit?: number;
  /** Fit this artboard, once per `n`. */
  centre?: { file: string; n: number } | null;
  /** Bumped when the canvas is shown again: the frames report once more. */
  epoch?: number;
  onZoom?: (zoom: number) => void;
  /** A temporary view's: a frame's rested height or widened width, to lay the view out with. */
  onFound?: (file: string, found: Found) => void;
}

type Drag =
  | { kind: "pan"; from: Point; start: View; moved: boolean }
  | { kind: "items"; from: Point; boards: Record<string, Point>; notes: Record<string, Point>; moved: boolean; click?: string };

type Moving = { boards: Record<string, Point>; notes: Record<string, Point> };

/** The surface's size, kept current as the column is resized. */
function useSurface(ref: RefObject<HTMLDivElement | null>): Size {
  const [size, setSize] = useState<Size>({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => {
      const box = node.getBoundingClientRect();
      setSize((was) => (was.width === box.width && was.height === box.height ? was : { width: box.width, height: box.height }));
    };
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(node);
    return () => watch.disconnect();
  }, [ref]);
  return size;
}

function shifted(points: Record<string, Point>, dx: number, dy: number, zoom: number): Record<string, Point> {
  return Object.fromEntries(
    Object.entries(points).map(([key, p]) => [key, { x: Math.round(p.x + dx / zoom), y: Math.round(p.y + dy / zoom) }]),
  );
}

/**
 * What the frames say, sent to the server: a frame's first size once per version of its file, its
 * errors once they stop arriving, and anything else as it comes. A temporary view reports nothing.
 *
 * The server keeps one report per frame, each replacing the last, so a report is made when it is
 * sent: an error waiting out its quiet time goes as the frame is then (its size may have come in
 * meanwhile), a report sent for the frame before then carries it and replaces it, and one still
 * waiting when the board goes is sent on the way out rather than lost.
 *
 * The one path every frame reports through, the board's and Play's alike. It also keeps, for his
 * next message, which frames are broken (`lib/canvas/view.ts`), a temporary view's too.
 */
export function useReports(host: string, slug: string | null) {
  const drawn = useRef(new Map<string, string>());
  const waiting = useRef(new Map<string, { timer: number; send: () => void }>());
  useEffect(() => {
    const pending = waiting.current;
    return () => {
      for (const { timer, send } of pending.values()) {
        window.clearTimeout(timer);
        send();
      }
      pending.clear();
    };
  }, []);
  return useCallback(
    (file: string, build: () => FrameReport, why: ReportWhy) => {
      frameErrors(host, file, build().errors.length > 0);
      if (!slug) return;
      const send = () => void Promise.resolve(reportFrame(slug, build())).catch(() => {});
      const now = () => {
        const queued = waiting.current.get(file);
        if (queued) window.clearTimeout(queued.timer);
        waiting.current.delete(file);
        send();
      };
      if (why === "drawn") {
        const version = build().file_version;
        if (drawn.current.get(file) === version) return;
        drawn.current.set(file, version);
        now();
        return;
      }
      if (why === "error") {
        const queued = waiting.current.get(file);
        if (queued) window.clearTimeout(queued.timer);
        const timer = window.setTimeout(() => {
          waiting.current.delete(file);
          send();
        }, ERROR_QUIET);
        waiting.current.set(file, { timer, send });
        return;
      }
      now();
    },
    [host, slug],
  );
}

export function CanvasBoard({ host, slug, version, index, files, base, fit: fitAsk = 0, centre = null, epoch = 0, onZoom, onFound }: CanvasBoardProps) {
  const client = useQueryClient();
  const view = useCanvasView(host);
  const page = currentPage(index, view.page);
  const editable = slug !== null;
  const surface = useRef<HTMLDivElement | null>(null);
  const size = useSurface(surface);
  // Where he left it on this page, if the board was here before (another tab, then back).
  const [kept] = useState(() => {
    const was = useCanvas.getState().cameras[host];
    return was && was.page === page ? was : null;
  });
  const [camera, setCamera] = useState<View | null>(kept?.view ?? null);
  const cam = camera ?? START;
  const touched = useRef(kept?.touched ?? false);
  const [moving, setMoving] = useState<Moving | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<(Point & { text?: string }) | null>(null);

  const latest = useRef({ index, version, cam, editable });
  latest.current = { index, version, cam, editable };

  // The page's artboards, in the canvas's order (anything the order forgot, after it).
  const onPage = useMemo(() => {
    const listed = index.order.filter((file) => index.boards[file]);
    const rest = Object.keys(index.boards).filter((file) => !listed.includes(file));
    return [...listed, ...rest].filter((file) => pageOfItem(index, index.boards[file]) === page);
  }, [index, page]);
  const notes = useMemo(
    () => Object.entries(index.notes).filter(([, note]) => pageOfItem(index, note) === page),
    [index, page],
  );
  const boxes = useMemo(
    () =>
      Object.fromEntries(
        onPage.map((file): [string, Box] => {
          const board = index.boards[file];
          return [file, { x: board.x, y: board.y, w: board.w, h: board.h }];
        }),
      ),
    [index, onPage],
  );
  const pageBoxes = useMemo(() => [...Object.values(boxes), ...notes.map(([, note]) => noteBox(note))], [boxes, notes]);
  // What fitting answers to: the page, and which artboards and rows are on it. Not heights or
  // positions (those change as pages grow and he drags) and not his own stickies. On a temporary
  // view, sizes too: they change only when a frame finds its own (`onFound`), each kept once.
  const found = editable ? "" : onPage.map((file) => `${boxes[file].w}x${boxes[file].h}`).join(",");
  const fitKey = `${page}\n${onPage.join("\n")}\n${notes
    .filter(([, note]) => note.kind === "title1")
    .map(([id]) => id)
    .join(",")}\n${found}`;

  const last = useRef({ key: "", ask: fitAsk, page, centre: 0 });
  useLayoutEffect(() => {
    const was = last.current;
    last.current = { key: fitKey, ask: fitAsk, page, centre: was.centre };
    if (centre && centre.n !== was.centre) {
      const box = boxes[centre.file];
      const next = box ? fit([box], size) : null;
      if (next) {
        last.current.centre = centre.n;
        touched.current = true;
        setCamera(next);
        return;
      }
    }
    if (was.ask !== fitAsk || was.page !== page) touched.current = false;
    if (touched.current && camera) return;
    const next = fit(pageBoxes, size);
    if (next) setCamera(next);
    // Fits on these changes only; `boxes`/`pageBoxes` change with every height and drag.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitKey, fitAsk, page, centre, size.width, size.height]);

  useEffect(() => {
    onZoom?.(cam.zoom);
  }, [cam.zoom, onZoom]);

  useEffect(() => {
    if (camera) useCanvas.getState().keepCamera(host, { page, view: camera, touched: touched.current });
  }, [camera, host, page]);

  /* Bound by hand, not through React's `onWheel`: React's is passive, and without
   * `preventDefault` ⌘+wheel reaches Chromium's own page zoom and a two-finger scroll moves the
   * conversation behind. */
  useEffect(() => {
    const node = surface.current;
    if (!node) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      touched.current = true;
      if (event.ctrlKey || event.metaKey) {
        const box = node.getBoundingClientRect();
        const at = { x: event.clientX - box.left, y: event.clientY - box.top };
        setCamera((was) => {
          const from = was ?? START;
          return zoomAbout(from, at, from.zoom * Math.exp(-event.deltaY / 240));
        });
        return;
      }
      setCamera((was) => {
        const from = was ?? START;
        return { ...from, x: from.x - event.deltaX, y: from.y - event.deltaY };
      });
    };
    node.addEventListener("wheel", wheel, { passive: false });
    return () => node.removeEventListener("wheel", wheel);
  }, []);

  /** His edits, written once; the canvas comes back as the server now holds it. */
  const commit = useCallback(
    async (ops: CanvasOp[]) => {
      if (!slug || !ops.length) return;
      try {
        const saved = await patchCanvas(slug, latest.current.version, ops);
        client.setQueryData<CanvasData>(keys.canvas(slug), (old) => (old ? { ...old, index: saved.index, version: saved.version } : old));
      } catch {
        void client.invalidateQueries({ queryKey: keys.canvas(slug) });
      }
    },
    [slug, client],
  );

  const drag = useRef<Drag | null>(null);
  /**
   * What the last press landed on. A captured press's click and dblclick are sent to the board
   * itself (Chromium retargets them to the capturing element), so a double-click reads this, not
   * its own target, to know whether it was on an artboard, a sticky or empty board.
   */
  const pressed = useRef<Element | null>(null);
  /** The rest of a press goes to the board, wherever the pointer wanders. */
  const capture = useCallback((event: ReactPointerEvent) => {
    try {
      surface.current?.setPointerCapture?.(event.pointerId);
    } catch {
      /* a pointer the browser no longer tracks: the drag still works while it stays over the board */
    }
  }, []);

  const onFrameDown = useCallback(
    (event: ReactPointerEvent, file: string) => {
      if (event.button !== 0) return;
      event.stopPropagation();
      const store = useCanvas.getState();
      if (event.shiftKey) {
        store.toggle(host, file);
        return;
      }
      const selected = store.byHost[host]?.selected ?? [];
      if (!selected.includes(file)) store.select(host, [file]);
      const group = selected.includes(file) ? selected : [file];
      const boards = latest.current.index.boards;
      drag.current = {
        kind: "items",
        from: { x: event.clientX, y: event.clientY },
        boards: Object.fromEntries(group.filter((one) => boards[one]).map((one) => [one, { x: boards[one].x, y: boards[one].y }])),
        notes: {},
        moved: false,
        click: file,
      };
      capture(event);
    },
    [host, capture],
  );

  const onNoteDown = useCallback((event: ReactPointerEvent, id: string) => {
    if (event.button !== 0) return;
    event.stopPropagation();
    const note = latest.current.index.notes[id];
    if (!note || !latest.current.editable) return;
    drag.current = { kind: "items", from: { x: event.clientX, y: event.clientY }, boards: {}, notes: { [id]: { x: note.x, y: note.y } }, moved: false };
    capture(event);
  }, [capture]);

  const onSurfaceDown = (event: ReactPointerEvent) => {
    // The middle button pans too, the habit every canvas shares.
    if (event.button !== 0 && event.button !== 1) return;
    drag.current = { kind: "pan", from: { x: event.clientX, y: event.clientY }, start: latest.current.cam, moved: false };
    capture(event);
  };

  const onMove = (event: ReactPointerEvent) => {
    const held = drag.current;
    if (!held) return;
    const dx = event.clientX - held.from.x;
    const dy = event.clientY - held.from.y;
    if (!held.moved && Math.hypot(dx, dy) < DRAG_SLOP) return;
    held.moved = true;
    if (held.kind === "pan") {
      touched.current = true;
      setCamera({ ...held.start, x: held.start.x + dx, y: held.start.y + dy });
      return;
    }
    if (!latest.current.editable) return;
    const zoom = latest.current.cam.zoom;
    setMoving({ boards: shifted(held.boards, dx, dy, zoom), notes: shifted(held.notes, dx, dy, zoom) });
  };

  const onUp = (event: ReactPointerEvent) => {
    const held = drag.current;
    drag.current = null;
    if (!held) return;
    if (held.kind === "pan") {
      if (!held.moved) useCanvas.getState().select(host, []);
      return;
    }
    if (!held.moved) {
      // A click on one of several selected: just that one.
      if (held.click) useCanvas.getState().select(host, [held.click]);
      return;
    }
    if (!latest.current.editable) return;
    const zoom = latest.current.cam.zoom;
    const dx = event.clientX - held.from.x;
    const dy = event.clientY - held.from.y;
    const boards = Object.entries(shifted(held.boards, dx, dy, zoom));
    const moved = Object.entries(shifted(held.notes, dx, dy, zoom));
    setMoving({ boards: Object.fromEntries(boards), notes: Object.fromEntries(moved) });
    const ops: CanvasOp[] = [];
    if (boards.length) ops.push({ op: "arrange", artboards: boards.map(([file, p]) => ({ file, x: p.x, y: p.y })) });
    if (moved.length) ops.push({ op: "notes", notes: moved.map(([id, p]) => ({ id, x: p.x, y: p.y })) });
    void commit(ops).finally(() => setMoving(null));
  };

  const onCancelDrag = () => {
    drag.current = null;
    setMoving(null);
  };

  const onDouble = (event: ReactMouseEvent) => {
    const target = (pressed.current ?? event.target) as HTMLElement;
    const opened = target.closest<HTMLElement>("[data-file]")?.dataset.file;
    if (opened) {
      useCanvas.getState().setMode(host, "focus", opened);
      return;
    }
    const note = target.closest<HTMLElement>("[data-note]")?.dataset.note;
    if (note) {
      if (editable && note !== "new" && latest.current.index.notes[note]?.kind !== "title1") setEditing(note);
      return;
    }
    if (!editable) return;
    const box = surface.current?.getBoundingClientRect();
    if (!box) return;
    const at = toWorld(cam, { x: event.clientX - box.left, y: event.clientY - box.top });
    setDraft({ x: Math.round(at.x), y: Math.round(at.y) });
    setEditing("");
  };

  const onCommitNote = (id: string | null, text: string) => {
    setEditing(null);
    if (id === null) {
      const at = draft;
      if (!at || !text) {
        setDraft(null);
        return;
      }
      // Shown as written until the canvas comes back with it.
      setDraft({ ...at, text });
      noteWritten(host, text);
      void commit([{ op: "notes", notes: [{ text, x: at.x, y: at.y, ...(page ? { page } : {}) }] }]).finally(() => setDraft(null));
      return;
    }
    const was = latest.current.index.notes[id];
    if (!was || was.text === text) return;
    noteWritten(host, text);
    void commit(text ? [{ op: "notes", notes: [{ id, text }] }] : [{ op: "remove_note", ids: [id] }]);
  };

  const onCancelNote = () => {
    setEditing(null);
    setDraft(null);
  };

  const onRest = useCallback(
    (file: string, h: number) => {
      if (slug) void commit([{ op: "arrange", artboards: [{ file, h }] }]);
      else onFound?.(file, { h });
    },
    [commit, slug, onFound],
  );
  const onWiden = useCallback((file: string, w: number) => onFound?.(file, { w }), [onFound]);
  const onReport = useReports(host, slug);
  const onLink = useCallback((link: FrameLink) => useCanvas.getState().setLink(host, link), [host]);
  const onPick = useCallback((pick: Picked) => useCanvas.getState().setPicked(host, pick), [host]);

  const rect = viewport(cam, size);
  const laidOut = size.width > 0 && size.height > 0;
  const live = laidOut ? liveFrames(boxes, rect, LIVE_MARGIN * Math.max(rect.w, rect.h)) : new Set<string>();
  const visible = laidOut ? nearViewport(boxes, rect, 0) : new Set<string>();
  const onScreen = onPage.filter((file) => visible.has(file)).join("\n");
  useEffect(() => {
    lookingAt(host, onScreen ? onScreen.split("\n") : []);
  }, [host, onScreen]);

  return (
    <div
      ref={surface}
      className="bg-muted relative size-full touch-none overflow-hidden select-none"
      onPointerDownCapture={(event) => {
        pressed.current = event.target as Element;
      }}
      onPointerDown={onSurfaceDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={onCancelDrag}
      onDoubleClick={onDouble}
    >
      <div data-world className="absolute top-0 left-0" style={{ transform: `translate(${cam.x}px, ${cam.y}px)` }}>
        {onPage.map((file) => {
          const fileVersion = files ? files[file] : "";
          return (
            <CanvasFrame
              key={`${file}@${fileVersion ?? "missing"}`}
              file={file}
              board={index.boards[file]}
              zoom={cam.zoom}
              at={moving?.boards[file]}
              version={fileVersion}
              base={base}
              live={live.has(file)}
              visible={visible.has(file)}
              selected={view.selected.includes(file)}
              through={view.pickOn}
              pickOn={view.pickOn}
              epoch={epoch}
              onReport={onReport}
              onRest={onRest}
              onWiden={onWiden}
              onLink={onLink}
              onPick={onPick}
              onPointerDown={onFrameDown}
            />
          );
        })}
        <CanvasNotes
          notes={notes}
          zoom={cam.zoom}
          at={moving?.notes ?? {}}
          editing={editing}
          draft={draft}
          onPointerDown={onNoteDown}
          onEdit={(id) => editable && setEditing(id)}
          onCommit={onCommitNote}
          onCancel={onCancelNote}
        />
      </div>
      {!onPage.length && !notes.length && !draft ? (
        <div className="text-muted-foreground text-ui pointer-events-none absolute inset-0 grid place-items-center">
          Nothing on this page yet.
        </div>
      ) : null}
    </div>
  );
}
