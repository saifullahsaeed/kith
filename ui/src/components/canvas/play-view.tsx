/**
 * One artboard, live: Play, and focus.
 *
 * **Play** runs the prototype. A click on a link inside the frame moves to the artboard it names,
 * when that artboard is on this canvas, in the state the link asks for (`?status=rejected`, which
 * the page reads as its props). Where he has been is a trail, as in a browser: Back, Forward, and
 * Start again. **Focus** (a double-click on the board) is the same view without following links:
 * he is looking at that one screen. In both, the arrows step through the page's screens in the
 * order they read on the board.
 *
 * **How it fits** is his choice and is remembered (`lib/canvas/play.ts`): all of it, its width,
 * its height, 100%, or the page laid out again at another width. A page laid out at a size it was
 * not designed at reports nothing: what overflows a phone is not news about a desktop screen.
 *
 * **Links come through the store.** The frame never navigates (its bridge prevents every link but
 * `#id`); it reports the click, the frame's own listener checks it (`protocol.accept`) and puts it
 * in the store, and this acts on it once, and only when it came from the artboard on screen.
 *
 * **Nothing opens by itself.** An `https:` link shows one inline strip, "Open <host>?", with the
 * whole address in its title; only his click opens it, in the system browser (`window.open` with
 * `noopener`, which the desktop shell hands to it). A frame's own script can report a link as
 * often as it likes; it cannot press that button.
 *
 * **Between two screens** the last one stays up until the next has drawn, so a flow does not
 * blink white at every step. It is the same iframe, still loaded, and only a picture by then.
 *
 * **Keys.** Escape goes back to the canvas, which comes back where he left it, with the screen he
 * ended on selected. A click inside the page gives the page the keyboard, so its bridge hands
 * back the keys Play uses and the page did not (`key`).
 */
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, ExternalLink, RotateCcw, SquareDashedMousePointer, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";

import { useReports } from "@/components/canvas/canvas-board";
import { CanvasFrame, type ReportWhy } from "@/components/canvas/canvas-frame";
import { Button } from "@/components/ui/button";
import { Dropdown } from "@/components/ui/dropdown";
import { IconButton } from "@/components/ui/icon-button";
import { pageOfItem, type CanvasIndex, type FrameReport } from "@/lib/canvas/api";
import type { Found } from "@/lib/canvas/found";
import { FIT_LABELS, FITS, follow, PLAY_PADDING, shownAt, step, type Fit, type Stop, type Trail } from "@/lib/canvas/play";
import type { PlayKey } from "@/lib/canvas/protocol";
import { nameOf, readingOrder } from "@/lib/canvas/rows";
import { useCanvas, useCanvasView, type FrameLink, type Picked } from "@/lib/canvas/store";
import { useSize } from "@/lib/canvas/use-size";
import { lookingAt } from "@/lib/canvas/view";
import { cn } from "@/lib/utils";

export interface PlayViewProps {
  host: string;
  slug: string | null;
  index: CanvasIndex;
  files: Record<string, string> | null;
  base: string | null;
  /** A temporary view's: a page widened to its content, kept by its pane for the board too. */
  onFound?: (file: string, found: Found) => void;
}

const ORIGIN = { x: 0, y: 0 };
const nothing = () => {};
/** The last screen stands in for the next one no longer than this. */
const STAND_IN = 700;
const FIT_OPTIONS = FITS.map((fit) => ({ value: fit, label: FIT_LABELS[fit] }));

/** Back to the board, with the screen he ended on selected when it is on the page he left. */
function leavePlay(host: string, index: CanvasIndex) {
  const store = useCanvas.getState();
  const view = store.byHost[host];
  const board = view?.file ? index.boards[view.file] : undefined;
  store.setMode(host, "canvas");
  if (!view?.file || !board) return;
  const camera = store.cameras[host];
  if (!camera || camera.page === pageOfItem(index, board)) store.select(host, [view.file]);
}

/** Play and focus are a step in from the canvas; Escape takes that step back, and nothing else. */
function useEscapeLeaves(host: string, leave: () => void) {
  const latest = useRef(leave);
  latest.current = leave;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const view = useCanvas.getState().byHost[host];
      if (!view || view.mode === "canvas") return;
      // An open menu takes this one, and so does a search with something in it.
      if (document.querySelector("[data-play] [role=listbox]")) return;
      const typing = (event.target as Element | null)?.closest?.<HTMLInputElement>("[data-screens] input");
      if (typing?.value) return;
      // Before the column's own Escape, which would take full width away as well.
      event.preventDefault();
      latest.current();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [host]);
}

export function PlayView({ host, slug, index, files, base, onFound }: PlayViewProps) {
  const view = useCanvasView(host);
  const file = view.file ?? "";
  const at = view.at ?? "";
  const playing = view.mode === "play";
  const fit = useCanvas((state) => state.fit);
  const hints = useCanvas((state) => state.hints);
  const [trail, setTrail] = useState<Trail>(() => ({ stops: [{ file, at }], here: 0 }));
  const [outside, setOutside] = useState<FrameLink | null>(null);
  const [notHere, setNotHere] = useState<string | null>(null);
  const root = useRef<HTMLDivElement | null>(null);
  const stage = useRef<HTMLDivElement | null>(null);
  const room = useSize(stage);
  const onReport = useReports(host, slug);

  const board = index.boards[file];
  const version = files ? files[file] : "";
  const leave = () => leavePlay(host, index);
  useEscapeLeaves(host, leave);

  // A link clicked on the board before Play opened is not one to follow now.
  useEffect(() => {
    useCanvas.getState().setLink(host, undefined);
    return () => useCanvas.getState().setLink(host, undefined);
  }, [host]);

  useEffect(() => {
    lookingAt(host, file ? [file] : []);
  }, [host, file]);

  // However he got here (a link, the arrows, the list of screens), it is where he has been.
  useEffect(() => {
    setTrail((was) => follow(was, { file, at }));
    setOutside(null);
    setNotHere(null);
    // The page he was in took the keyboard with it when it went. Never from what he is writing.
    const active = document.activeElement;
    if (!active || active === document.body || root.current?.contains(active)) root.current?.focus({ preventScroll: true });
  }, [file, at]);

  const go = (to: Stop) => useCanvas.getState().setMode(host, useCanvas.getState().byHost[host]?.mode ?? "play", to.file, to.at);
  const along = (by: number) => {
    const next = step(trail, by);
    if (!next) return;
    setTrail(next);
    go(next.stops[next.here]);
  };

  const order = useMemo(() => (board ? readingOrder(index, pageOfItem(index, board)) : []), [index, board]);
  const place = order.indexOf(file);
  const beside = (by: number) => {
    const next = order[place + by];
    if (place >= 0 && next) go({ file: next, at: "" });
  };

  const link = view.link;
  const latest = useRef({ file, at, playing, index });
  latest.current = { file, at, playing, index };
  useEffect(() => {
    // Gone already: taken, or one from before Play that the mount cleared.
    if (!link || useCanvas.getState().byHost[host]?.link !== link) return;
    useCanvas.getState().setLink(host, undefined);
    const now = latest.current;
    // Only the artboard on screen moves Play.
    if (link.file !== now.file) return;
    if (link.external) {
      // The question he is reading stays put until he answers it: a frame cannot swap the host
      // under his cursor with a second link.
      setNotHere(null);
      setOutside((asked) => asked ?? link);
      return;
    }
    const state = link.at ?? "";
    if (!now.playing || (link.href === now.file && state === now.at)) return;
    if (!now.index.boards[link.href]) {
      setNotHere(link.href || "the canvas's folder");
      return;
    }
    useCanvas.getState().setMode(host, "play", link.href, state);
  }, [link, host]);

  const open = () => {
    if (!outside) return;
    window.open(outside.href, "_blank", "noopener");
    setOutside(null);
  };

  const onLink = useCallback((one: FrameLink) => useCanvas.getState().setLink(host, one), [host]);
  const onPick = useCallback((pick: Picked) => useCanvas.getState().setPicked(host, pick), [host]);
  const onWiden = useCallback((which: string, w: number) => onFound?.(which, { w }), [onFound]);

  const keys = (key: PlayKey) => {
    if (key === "Escape") leave();
    else beside(key === "ArrowLeft" ? -1 : 1);
  };
  const onKeyDown = (event: ReactKeyboardEvent) => {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    if ((event.target as HTMLElement).closest("input,textarea,select,[contenteditable],[role=listbox]")) return;
    event.preventDefault();
    keys(event.key);
  };

  const shown = board ? shownAt(fit, board, room) : null;
  const current = board && shown ? { key: `${file}${at}@${version ?? "missing"}`, file, at, board, version, shown } : null;
  const { drawn, last } = useStandIn(current);

  const own = useRef(true);
  // A report says how the file draws: not at another size, and not in a state a link asked for.
  own.current = (shown?.own ?? true) && !at.startsWith("?");
  const report = useCallback(
    (which: string, build: () => FrameReport, why: ReportWhy) => {
      if (why !== "again") drawn();
      if (own.current) onReport(which, build, why);
    },
    [drawn, onReport],
  );
  return (
    <div ref={root} data-play tabIndex={-1} onKeyDown={onKeyDown} className="@container flex h-full min-h-0 flex-col outline-none">
      <div className="border-border bg-background flex h-9 shrink-0 items-center gap-1 border-b px-2">
        {playing ? (
          <>
            <IconButton label="Back" size="xs" disabled={trail.here === 0} onClick={() => along(-1)}>
              <ArrowLeft />
            </IconButton>
            <IconButton label="Forward" size="xs" disabled={trail.here >= trail.stops.length - 1} onClick={() => along(1)}>
              <ArrowRight />
            </IconButton>
            <IconButton label="Start again" size="xs" disabled={trail.here === 0} onClick={() => along(-trail.here)}>
              <RotateCcw />
            </IconButton>
          </>
        ) : (
          <span className="text-muted-foreground text-ui-xs shrink-0">Focus</span>
        )}
        <span className="text-foreground text-ui-sm min-w-0 truncate" title={at ? `${file} ${at}` : file}>
          {nameOf(index, file)}
        </span>
        {notHere ? (
          <span className="text-muted-foreground text-ui-xs min-w-0 truncate">· {notHere} isn't on this canvas</span>
        ) : null}
        <div className="ms-auto flex shrink-0 items-center gap-0.5">
          {order.length > 1 && place >= 0 ? (
            <>
              <IconButton label="Previous screen" size="xs" disabled={place === 0} onClick={() => beside(-1)}>
                <ChevronLeft />
              </IconButton>
              <span className="text-muted-foreground text-ui-xs tabular-nums @max-[26rem]:hidden">
                {place + 1} / {order.length}
              </span>
              <IconButton label="Next screen" size="xs" disabled={place === order.length - 1} onClick={() => beside(1)}>
                <ChevronRight />
              </IconButton>
            </>
          ) : null}
          {playing ? (
            <IconButton label="Show the links" size="xs" pressed={hints} onClick={() => useCanvas.getState().setHints(!hints)}>
              <SquareDashedMousePointer />
            </IconButton>
          ) : null}
          <Dropdown
            variant="bare"
            align="end"
            ariaLabel="How it fits"
            triggerClassName="h-6 tabular-nums whitespace-nowrap"
            value={fit}
            trigger={shown ? `${Math.round(shown.zoom * 100)}%` : FIT_LABELS[fit]}
            options={FIT_OPTIONS}
            onChange={(next) => useCanvas.getState().setFit(next as Fit)}
          />
          <IconButton label="Back to the canvas" size="xs" onClick={leave}>
            <X />
          </IconButton>
        </div>
      </div>
      {outside ? (
        <div
          role="status"
          title={outside.href}
          className="border-border bg-accent/50 text-ui-sm flex h-8 shrink-0 items-center gap-2 border-b px-3"
        >
          <ExternalLink className="text-muted-foreground size-3.5 shrink-0" />
          <span className="min-w-0 truncate">
            Open <span className="font-medium">{outside.host}</span>?
          </span>
          <Button size="xs" variant="outline" className="ms-auto" onClick={open}>
            Open
          </Button>
          <IconButton label="Don't open it" size="xs" onClick={() => setOutside(null)}>
            <X />
          </IconButton>
        </div>
      ) : null}
      <div ref={stage} className="bg-muted min-h-0 flex-1 overflow-auto">
        {current ? (
          <div className="flex min-h-full" style={{ padding: fit === "window" ? 0 : PLAY_PADDING }}>
            <div
              // Centred by its margins, which give way when it is bigger than the window, so its
              // left edge can always be scrolled to.
              className={cn("relative shrink-0", current.board.expand === "fill" ? "mx-auto" : "m-auto")}
              style={{ width: current.shown.w * current.shown.zoom, height: current.shown.h * current.shown.zoom }}
            >
              {[current, ...(last ? [last] : [])].map((one) => {
                const front = one === current;
                return (
                  <div key={one.key} className={cn("absolute top-0 left-0", !front && "pointer-events-none z-10")} aria-hidden={!front}>
                    <CanvasFrame
                      file={one.file}
                      board={
                        one.shown.w === one.board.w && one.shown.h === one.board.h
                          ? one.board
                          : { ...one.board, w: one.shown.w, h: one.shown.h, widens: false }
                      }
                      zoom={one.shown.zoom}
                      at={ORIGIN}
                      version={one.version}
                      state={one.at}
                      base={base}
                      live
                      visible
                      selected={false}
                      bare
                      // The page is his to use: no shield over it.
                      through={front}
                      pickOn={front && view.pickOn}
                      play={{ hints: front && playing && hints }}
                      epoch={0}
                      onReport={front ? report : undefined}
                      onRest={nothing}
                      onWiden={front ? onWiden : undefined}
                      onLink={front ? onLink : nothing}
                      onKey={front ? keys : undefined}
                      onPick={front ? onPick : nothing}
                      onPointerDown={nothing}
                    />
                  </div>
                );
              })}
            </div>
          </div>
        ) : (
          <div className="text-muted-foreground text-ui grid h-full place-items-center px-6 text-center">
            That artboard isn't on the canvas any more.
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * The screen before, kept up until the one now asked for has drawn (`drawn`), or `STAND_IN` has
 * passed. Only one that had drawn itself: a screen he skipped past was never on show.
 */
function useStandIn<T extends { key: string }>(current: T | null): { drawn: () => void; last: T | null } {
  const [ready, setReady] = useState<string | null>(null);
  const held = useRef<T | null>(null);
  const key = current?.key ?? null;
  const keyNow = useRef(key);
  keyNow.current = key;
  if (current && ready === current.key) held.current = current;
  const drawn = useCallback(() => setReady(keyNow.current), []);
  useEffect(() => {
    const timer = window.setTimeout(() => setReady(key), STAND_IN);
    return () => window.clearTimeout(timer);
  }, [key]);
  const last = held.current && ready !== key && held.current.key !== key ? held.current : null;
  return { drawn, last };
}
