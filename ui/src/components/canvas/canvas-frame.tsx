/**
 * One artboard: a sealed, live page at its own width, scaled to the board's zoom.
 *
 * **The page is the file.** `<iframe sandbox="allow-scripts">`, never same-origin, loading the
 * artboard from its ticket at `w` CSS px: its media queries and `100vw` see its own width, not
 * the column's. Only the iframe is scaled (a `transform`, never CSS `zoom`); the name strip, the
 * shadow and the selection are drawn at screen size, so they read the same at any zoom.
 *
 * **Heights** (the bridge's rulings, `lib/canvas/protocol.ts`):
 * - A page frame (`expand: "fill"`) starts at its board `h` and is sized to exactly the height the
 *   page reports, in whole px, with nothing on the iframe that could make it differ. A fixed one
 *   stays at `h` and shows overflow as a badge.
 * - The frame is told which it is on every load (a reload starts it afresh).
 * - A page whose height follows its own viewport (`min-height: 100vh` plus a margin) grows the
 *   frame by the same step on every report, right after each resize. Two reports in a row past
 *   the height just set, by the same amount, each within `PROMPT` of the frame being sized to it,
 *   mean that (R37). A later report is the page growing on its own (images, a list in batches)
 *   and starts the count again. The bridge judges the same thing better (it sees its viewport)
 *   and says `bound`. Either way the frame goes back to the height it loaded at, the screen the
 *   page was drawn for, and stays there, scrollable, until it reloads (R39).
 * - A held frame's height is never saved: it is an accident of the viewport the follows left the
 *   page at, and saved it is where the next open starts, so the page climbs every open. Out of
 *   view, a page frame starts again at its board's height, for the same reason.
 *
 * **Width** is the board's. A page that declared no size (`widens`, a temporary view's default)
 * and is laid out wider than its frame asks its host, once, to widen it to its content, up to
 * `MAX_WIDTH` (F2). It asks once its width has held still for `WIDEN_AFTER`, with the latest
 * width, if that is still wider than the frame (M4): a page's first layout can come before its
 * last stylesheet (talk-next reports 1450, then 1536 a moment later), and asking at the first
 * would leave it clipped for good; one that was wide for a moment and fits now is not widened. The host
 * owns the width, since it lays out the row and the zoom: it answers with a wider board and no
 * `widens`. Asking touches no height state, so a widening never restarts the height's settle, and
 * a `100vw` page, exactly as wide as its frame, never asks.
 *
 * **What it says.** Its first size for a version of the file says it drew; each new error says
 * so again with every error since it loaded; no size within 5s of loading while on screen says
 * it didn't render. A page frame whose height has rested is saved, so the rows below make room.
 *
 * **What it is told,** besides its mode: the artboard's saved `props` (its tweaks), on every load
 * and whenever they change, so a component draws with what the canvas saved rather than its
 * defaults; and whether pick mode is on, the same way.
 */
import { memo, useEffect, useReducer, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";

import { frameSrc, type CanvasBoard, type FrameError, type FrameReport } from "@/lib/canvas/api";
import { accept, MAX_WIDTH, send, sendMode, type BridgeMessage, type PlayKey } from "@/lib/canvas/protocol";
import { stem } from "@/lib/canvas/rows";
import type { FrameLink, Picked } from "@/lib/canvas/store";
import { cn } from "@/lib/utils";

export type ReportWhy = "drawn" | "error" | "silent" | "again";

/** How long a loaded frame on screen has to report a size before it is marked as not drawing. */
export const SILENT_AFTER = 5000;
/** A page that has not finished loading by now gives its place in the queue to the next. */
export const LOAD_AFTER = 4000;
/** A page frame whose height has not changed for this long has come to rest, and is saved. */
export const REST_AFTER = 1000;
/** And its height is saved at most this often. */
export const SAVE_EVERY = 2000;
/** Narrower than this on screen, the name strip keeps the name and the badges, not the size. */
const ROOM_FOR_SIZE = 240;
/** Narrower than this, a name is a letter and two dots over the row's title: the strip goes, the
 *  name is said on hover, and a screen with something wrong is ringed instead of badged. */
const ROOM_FOR_NAME = 48;
/** A page wider than its defaulted frame is widened once its width has held still this long. */
export const WIDEN_AFTER = 500;
/** A report this soon after the frame was sized answers that resize (R37). */
export const PROMPT = 200;
/** Overflow smaller than this is rounding, not content. */
const SLACK = 2;
const MAX_ERRORS = 20;
const NOT_DRAWN: FrameError = { kind: "render", message: "It didn't render: no size within 5s of loading." };

export interface CanvasFrameProps {
  file: string;
  board: CanvasBoard;
  zoom: number;
  /** Where a drag has it, until the move is saved. */
  at?: { x: number; y: number };
  /** The file's version; `undefined` while the file is not there yet; "" for a view with no versions. */
  version: string | undefined;
  base: string | null;
  live: boolean;
  visible: boolean;
  selected: boolean;
  /** Let the pointer through to the page (pick mode) rather than to the board. */
  through: boolean;
  pickOn: boolean;
  /** Bumped when the canvas is shown again: say what the frame did once more. */
  epoch: number;
  /** `build` makes the report as the frame is when it is called: a report queued now and sent
   *  later says what is true when it goes, not what was true when it was queued. Absent for a
   *  frame that is only a picture of the page (the chat's thumbnails, the file viewer): only the
   *  canvas says what its frames did. */
  onReport?: (file: string, build: () => FrameReport, why: ReportWhy) => void;
  onRest: (file: string, height: number) => void;
  /** A board with `widens` whose page is wider than it: widen it to `width` (at most `MAX_WIDTH`).
   *  Asked once. Absent where the frame is only a picture (the chat's thumbnails). */
  onWiden?: (file: string, width: number) => void;
  onLink: (link: FrameLink) => void;
  /** The page has loaded, or taken too long to: the next one waiting may start. */
  onLoaded?: (file: string) => void;
  /** Play: tell the page it is being played, and whether to outline its links. */
  play?: { hints: boolean };
  /** Play: a key the page did not use. */
  onKey?: (key: PlayKey) => void;
  /** Play: the state a link opened this page in (`?status=rejected#history`). */
  state?: string;
  /** Play: no name strip over the frame, since Play's own bar says it, unless it broke. */
  bare?: boolean;
  onPick: (pick: Picked) => void;
  onPointerDown: (event: ReactPointerEvent, file: string) => void;
}

type Status = "waiting" | "drawn" | "silent";

/** What this version of the page has said since it was put on the board. */
interface Runtime {
  /** A page frame's height, in board px. */
  height: number;
  /** The page's last reported content height. */
  measured: number | null;
  status: Status;
  errors: FrameError[];
  overflow: boolean;
  /** The frame has been told its mode since its document last loaded. */
  told: boolean;
  /** The height this document loaded at. */
  start: number;
  /** The guard: the height last set and when the frame was sized to it (-Infinity: not by a
   *  follow), the prompt overshoot of the report before, and whether it holds. */
  set: number;
  setAt: number;
  overshoot: number | null;
  held: boolean;
  saved: number;
  savedAt: number;
}

export const CanvasFrame = memo(function CanvasFrame(props: CanvasFrameProps) {
  const { file, board, zoom, at, version, base, live, visible, selected, through, epoch } = props;
  const follow = board.expand === "fill";
  const latest = useRef(props);
  latest.current = props;
  const frame = useRef<HTMLIFrameElement | null>(null);
  const st = useRef<Runtime>({
    height: board.h,
    measured: null,
    status: "waiting",
    errors: [],
    overflow: false,
    told: false,
    start: board.h,
    set: board.h,
    setAt: -Infinity,
    overshoot: null,
    held: false,
    saved: board.h,
    savedAt: 0,
  });
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const [loaded, setLoaded] = useState(false);
  const rest = useRef<number | undefined>(undefined);
  /** The widening: the page's latest width, the timer that asks with it, and whether it has. */
  const widen = useRef<{ latest: number; timer: number | undefined; asked: boolean }>({ latest: 0, timer: undefined, asked: false });
  const s = st.current;

  const build = (): FrameReport => {
    const now = st.current;
    const silent = now.status === "silent";
    return {
      file,
      file_version: version ?? "",
      errors: silent ? [...now.errors, NOT_DRAWN] : [...now.errors],
      overflow: now.overflow,
      height: silent ? null : now.measured,
    };
  };
  const report = (why: ReportWhy) => latest.current.onReport?.(file, build, why);

  /** A page frame's height has stopped changing: save it, unless the canvas has it already. */
  const save = () => {
    const now = st.current;
    const height = now.height;
    if (now.held || height === latest.current.board.h || height === now.saved) return;
    const wait = now.savedAt + SAVE_EVERY - Date.now();
    if (wait > 0) {
      rest.current = window.setTimeout(save, wait);
      return;
    }
    now.saved = height;
    now.savedAt = Date.now();
    latest.current.onRest(file, height);
  };

  /** The page grows with its viewport: a screen tall, as it loaded, held, and never saved. */
  const hold = () => {
    const now = st.current;
    now.held = true;
    window.clearTimeout(rest.current);
    now.height = now.start;
    now.set = now.start;
  };

  const onSize = (reported: number, width?: number) => {
    const el = frame.current;
    if (!el) return;
    const now = st.current;
    const height = Math.round(reported);
    if (!now.told) {
      now.told = true;
      sendMode(el, follow);
    }
    now.measured = height;
    // On a board whose size nobody chose: once the page's width has held still, ask to widen to
    // it if it is wider than the frame. The height is left be.
    const { board: shownBoard, onWiden } = latest.current;
    const w = widen.current;
    const pageWidth = width === undefined ? null : Math.min(MAX_WIDTH, Math.ceil(width));
    if (onWiden && shownBoard.widens && !w.asked && pageWidth !== null && pageWidth !== w.latest) {
      w.latest = pageWidth;
      window.clearTimeout(w.timer);
      w.timer = undefined;
      if (pageWidth > shownBoard.w + SLACK) {
        w.timer = window.setTimeout(() => {
          w.timer = undefined;
          const { board: shown, onWiden: ask } = latest.current;
          if (!shown.widens || w.latest <= shown.w + SLACK) return;
          w.asked = true;
          ask?.(file, w.latest);
        }, WIDEN_AFTER);
      }
    }
    let dirty = false;
    let resized = false;
    if (follow && !now.held) {
      const overshoot = height - now.set;
      const prompt = Date.now() - now.setAt <= PROMPT;
      if (overshoot > 0 && prompt && overshoot === now.overshoot) {
        hold();
        dirty = true;
      } else {
        // Only a prompt overshoot counts; anything else starts the count again.
        now.overshoot = overshoot > 0 && prompt ? overshoot : null;
        if (height !== now.set) {
          now.set = height;
          now.setAt = Date.now();
          now.height = height;
          dirty = true;
          resized = true;
        }
      }
    }
    const shown = follow ? now.height : latest.current.board.h;
    const overflow = height > shown + SLACK;
    if (overflow !== now.overflow) {
      now.overflow = overflow;
      dirty = true;
    }
    const first = now.status !== "drawn";
    if (first) {
      now.status = "drawn";
      dirty = true;
    }
    if (dirty) redraw();
    if (first) report("drawn");
    // At rest is the frame's height, not the page's reports: a held frame, or a carousel the
    // frame does not follow, reports forever and is still a frame of one height to save.
    if (resized) {
      window.clearTimeout(rest.current);
      rest.current = window.setTimeout(save, REST_AFTER);
    }
  };

  /** The bridge found it so. */
  const onBound = () => {
    const now = st.current;
    if (!follow || now.held) return;
    hold();
    now.overflow = now.measured !== null && now.measured > now.height + SLACK;
    redraw();
  };

  const onError = (kind: string, message: string) => {
    const now = st.current;
    if (now.errors.length >= MAX_ERRORS || now.errors.some((one) => one.kind === kind && one.message === message)) return;
    now.errors = [...now.errors, { kind, message }];
    redraw();
    report("error");
  };

  const handle = (message: BridgeMessage) => {
    switch (message.type) {
      case "size":
        return onSize(message.height, message.width);
      case "bound":
        return onBound();
      case "error":
        return onError(message.kind, message.message);
      case "link":
        return latest.current.onLink({
          file,
          href: message.href,
          ...(message.at ? { at: message.at } : {}),
          ...(message.external ? { external: true as const, host: message.host } : {}),
        });
      case "key":
        return latest.current.onKey?.(message.key);
      case "pick":
        return latest.current.onPick({ file, selector: message.selector, text: message.text, tag: message.tag, rect: message.rect });
    }
  };
  const handler = useRef(handle);
  handler.current = handle;

  // Everything the page posts comes to the parent window; only this frame's own window is it.
  useEffect(() => {
    if (!live) return;
    const listen = (event: MessageEvent) => {
      const el = frame.current;
      if (!el) return;
      const message = accept(event, el, latest.current.pickOn);
      if (message) handler.current(message);
    };
    window.addEventListener("message", listen);
    return () => window.removeEventListener("message", listen);
  }, [live]);

  // Away from the view the iframe goes; the next one is a new document that must be told again.
  // It starts at the board's height, as any page frame does: kept at the height it had followed
  // to, a page bound to its viewport lays out there and grows a step past it.
  useEffect(() => {
    if (live) return;
    setLoaded(false);
    const now = st.current;
    now.told = false;
    const { board: was } = latest.current;
    if (was.expand !== "fill") return;
    const h = was.h;
    now.held = false;
    now.overshoot = null;
    now.setAt = -Infinity;
    now.start = h;
    now.set = h;
    if (now.height === h) return;
    now.height = h;
    redraw();
  }, [live]);

  /** The saved props, once per value for each document: the bridge keeps them for `__dc`. */
  const propsSent = useRef<string | null>(null);
  /** Whether this document has been told pick mode is on. */
  const pickSent = useRef(false);
  const giveProps = (el: HTMLIFrameElement) => {
    const props = latest.current.board.props;
    const key = JSON.stringify(props ?? {});
    if (propsSent.current === key) return;
    propsSent.current = key;
    if (props && key !== "{}") send(el, { dc: 1, type: "props", props });
  };

  const sendPlay = (el: HTMLIFrameElement) => {
    const { play } = latest.current;
    if (play) send(el, { dc: 1, type: "play", on: true, hints: play.hints });
  };

  const onLoad = () => {
    const el = frame.current;
    if (!el) return;
    latest.current.onLoaded?.(file);
    const now = st.current;
    sendMode(el, follow);
    propsSent.current = null;
    giveProps(el);
    pickSent.current = latest.current.pickOn;
    if (pickSent.current) send(el, { dc: 1, type: "pick", on: true });
    sendPlay(el);
    now.told = true;
    // A reload starts the guard afresh: the page may have changed, and a load is no resize.
    now.start = now.height;
    now.set = now.height;
    now.setAt = -Infinity;
    now.overshoot = null;
    now.held = false;
    setLoaded(true);
  };

  // Kith turned a board into a page frame or back: the frame must hear it now, not on a reload.
  const modeWas = useRef(follow);
  useEffect(() => {
    if (modeWas.current === follow) return;
    modeWas.current = follow;
    const el = frame.current;
    if (el && loaded) sendMode(el, follow);
    const now = st.current;
    now.set = now.height;
    now.setAt = -Infinity;
    now.overshoot = null;
    now.held = false;
  }, [follow, loaded]);

  // Tweaked in the panel, or by Kith: the page redraws with them now, not on its next load.
  const propsKey = JSON.stringify(board.props ?? {});
  useEffect(() => {
    if (loaded && frame.current) giveProps(frame.current);
    // `giveProps` reads the latest board through a ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [propsKey, loaded]);

  // Pick mode on or off: the page outlines what it would pick, and reports a click, only while on.
  const pickOn = props.pickOn;
  useEffect(() => {
    if (!loaded || !frame.current || pickSent.current === pickOn) return;
    pickSent.current = pickOn;
    send(frame.current, { dc: 1, type: "pick", on: pickOn });
  }, [pickOn, loaded]);

  const hints = props.play?.hints;
  useEffect(() => {
    if (loaded && frame.current && hints !== undefined) sendPlay(frame.current);
    // `sendPlay` reads the latest props through a ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hints, loaded]);

  // A page that hangs (a script the network never answers) must not hold its place in the queue.
  useEffect(() => {
    if (!live || loaded) return;
    const timer = window.setTimeout(() => latest.current.onLoaded?.(file), LOAD_AFTER);
    return () => window.clearTimeout(timer);
  }, [live, loaded, file]);

  // Before the page has said anything, a page frame is as tall as its board says.
  useEffect(() => {
    const now = st.current;
    if (now.measured !== null || now.height === board.h) return;
    now.height = board.h;
    now.start = board.h;
    now.set = board.h;
    now.saved = board.h;
    redraw();
  }, [board.h]);

  // Loaded, on screen, and silent for 5s: it didn't render. Off screen Chromium draws nothing,
  // so the clock runs only while it can be seen.
  const status = s.status;
  useEffect(() => {
    if (!live || !loaded || !visible || status !== "waiting") return;
    const timer = window.setTimeout(() => {
      const now = st.current;
      if (now.status !== "waiting") return;
      now.status = "silent";
      redraw();
      report("silent");
    }, SILENT_AFTER);
    return () => window.clearTimeout(timer);
    // `report` reads the latest of everything through refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, loaded, visible, status]);

  // Shown again (`canvas read` asks whether anything has reported since): say it once more.
  const lastEpoch = useRef(epoch);
  useEffect(() => {
    if (lastEpoch.current === epoch) return;
    lastEpoch.current = epoch;
    if (st.current.status !== "waiting") report("again");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [epoch]);

  useEffect(
    () => () => {
      window.clearTimeout(rest.current);
      window.clearTimeout(widen.current.timer);
    },
    [],
  );

  const missing = version === undefined;
  const height = follow ? s.height : board.h;
  const where = at ?? board;
  const title = board.title || stem(file);
  const src = base && !missing ? frameSrc(base, file, version, props.state) : null;
  const tiny = !props.bare && board.w * zoom < ROOM_FOR_NAME;
  const wrong = s.status === "silent" || s.errors.length > 0;

  return (
    <div
      data-file={file}
      // Selected (and so anything being dragged) above its neighbours.
      className={cn("absolute", selected && "z-10")}
      style={{ left: where.x * zoom, top: where.y * zoom, width: board.w * zoom, height: height * zoom }}
      onPointerDown={(event) => latest.current.onPointerDown(event, file)}
    >
      <div
        className={cn(
          "absolute bottom-full left-0 flex w-full min-w-0 items-center gap-1.5 overflow-hidden pb-1.5 text-ui-xs whitespace-nowrap",
          (tiny || (props.bare && !wrong)) && "hidden",
        )}
      >
        {tiny ? null : (
          <span className={cn("min-w-0 truncate", selected ? "text-foreground" : "text-muted-foreground")}>{title}</span>
        )}
        {board.w * zoom >= ROOM_FOR_SIZE ? (
          <span className="text-muted-foreground/70 shrink-[2] truncate tabular-nums">
            · {board.w}×{height}
          </span>
        ) : null}
        <span className="ms-auto flex shrink-0 items-center gap-1">
          {s.status === "silent" ? <Badge tone="bad">didn't render</Badge> : null}
          {s.errors.length ? (
            <Badge tone="bad" title={s.errors.map((one) => `${one.kind}: ${one.message}`).join("\n")}>
              {s.errors.length} error{s.errors.length === 1 ? "" : "s"}
            </Badge>
          ) : null}
          {s.overflow && s.measured !== null ? (
            <Badge title={`The page is ${s.measured}px tall; the frame shows ${height}px.`}>overflows</Badge>
          ) : null}
        </span>
      </div>
      <div
        className={cn(
          "relative size-full overflow-hidden",
          missing ? "bg-card/60 border border-dashed border-border" : "bg-white shadow-sm ring-1 ring-border",
          tiny && wrong && "ring-destructive ring-2",
          selected && "ring-foreground/60 ring-2",
        )}
      >
        {live && src ? (
          <iframe
            ref={frame}
            sandbox="allow-scripts"
            src={src}
            title={title}
            onLoad={onLoad}
            className="absolute top-0 left-0 block origin-top-left border-0 p-0"
            style={{ width: board.w, height, transform: `scale(${zoom})` }}
          />
        ) : (
          <div data-placeholder className="absolute inset-0 grid place-items-center">
            {missing ? <span className="text-muted-foreground text-ui-sm">drawing…</span> : null}
          </div>
        )}
        {/* The board's, not the page's: select, drag and zoom work over a live page. */}
        <div data-shield title={tiny ? title : undefined} className={cn("absolute inset-0", through && "pointer-events-none")} />
      </div>
    </div>
  );
});

function Badge({ tone, title, children }: { tone?: "bad"; title?: string; children: ReactNode }) {
  return (
    <span
      title={title}
      className={cn(
        "rounded-sm px-1 text-ui-2xs leading-4 font-medium",
        tone === "bad" ? "bg-destructive/10 text-destructive" : "bg-accent text-accent-foreground",
      )}
    >
      {children}
    </span>
  );
}
