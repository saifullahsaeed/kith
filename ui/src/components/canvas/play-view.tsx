/**
 * One artboard at 1:1, live: Play, and focus.
 *
 * **Play** runs the prototype. A click on a link inside the frame moves to the artboard it names,
 * when that artboard is on this canvas, and the one before goes on a back stack. **Focus** (a
 * double-click on the board) is the same view without moving: he is looking at that one screen.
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
 * **Escape** goes back to the canvas, which comes back where he left it: this view never moves
 * the board's camera, its page or its selection. A key pressed inside the frame stays in the
 * frame, so the strip has its own way back.
 *
 * The frame is the board's `CanvasFrame` at zoom 1: the same sealed iframe, the same sizing, the
 * same report path (`useReports`).
 */
import { ArrowLeft, ExternalLink, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { useReports } from "@/components/canvas/canvas-board";
import { CanvasFrame } from "@/components/canvas/canvas-frame";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import type { CanvasIndex } from "@/lib/canvas/api";
import type { Found } from "@/lib/canvas/found";
import { useCanvas, useCanvasView, type FrameLink, type Picked } from "@/lib/canvas/store";
import { lookingAt } from "@/lib/canvas/view";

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

function stem(file: string): string {
  const name = file.split("/").pop() ?? file;
  return name.replace(/\.dc\.html$/i, "").replace(/\.html?$/i, "");
}

/** Play and focus are a step in from the canvas; Escape takes that step back, and nothing else. */
function useEscapeLeaves(host: string) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const view = useCanvas.getState().byHost[host];
      if (!view || view.mode === "canvas") return;
      // Before the column's own Escape, which would take full width away as well.
      event.preventDefault();
      useCanvas.getState().setMode(host, "canvas");
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [host]);
}

export function PlayView({ host, slug, index, files, base, onFound }: PlayViewProps) {
  const view = useCanvasView(host);
  const file = view.file ?? "";
  const playing = view.mode === "play";
  const [back, setBack] = useState<string[]>([]);
  const [outside, setOutside] = useState<FrameLink | null>(null);
  const [notHere, setNotHere] = useState<string | null>(null);
  const onReport = useReports(host, slug);
  useEscapeLeaves(host);

  // A link clicked on the board before Play opened is not one to follow now.
  useEffect(() => {
    useCanvas.getState().setLink(host, undefined);
    return () => useCanvas.getState().setLink(host, undefined);
  }, [host]);

  useEffect(() => {
    lookingAt(host, file ? [file] : []);
  }, [host, file]);

  const link = view.link;
  const latest = useRef({ file, playing, index });
  latest.current = { file, playing, index };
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
    if (!now.playing || link.href === now.file) return;
    if (!now.index.boards[link.href]) {
      setNotHere(link.href || "the canvas's folder");
      return;
    }
    setOutside(null);
    setNotHere(null);
    setBack((stack) => [...stack, now.file]);
    useCanvas.getState().setMode(host, "play", link.href);
  }, [link, host]);

  const goBack = () => {
    const to = back[back.length - 1];
    if (to === undefined) return;
    setBack((stack) => stack.slice(0, -1));
    setOutside(null);
    setNotHere(null);
    useCanvas.getState().setMode(host, "play", to);
  };
  const leave = () => useCanvas.getState().setMode(host, "canvas");
  const open = () => {
    if (!outside) return;
    window.open(outside.href, "_blank", "noopener");
    setOutside(null);
  };

  const onLink = useCallback((one: FrameLink) => useCanvas.getState().setLink(host, one), [host]);
  const onPick = useCallback((pick: Picked) => useCanvas.getState().setPicked(host, pick), [host]);
  const onWiden = useCallback((file: string, w: number) => onFound?.(file, { w }), [onFound]);

  const board = index.boards[file];
  const version = files ? files[file] : "";
  const title = board?.title || stem(file);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="border-border bg-background flex h-9 shrink-0 items-center gap-1 border-b px-2">
        {playing ? (
          <IconButton label="Back" size="xs" disabled={!back.length} onClick={goBack}>
            <ArrowLeft />
          </IconButton>
        ) : null}
        <span className="text-muted-foreground text-ui-xs shrink-0">{playing ? "Play" : "Focus"}</span>
        <span className="text-foreground text-ui-sm min-w-0 truncate">{title}</span>
        {notHere ? (
          <span className="text-muted-foreground text-ui-xs min-w-0 truncate">· {notHere} isn't on this canvas</span>
        ) : null}
        <IconButton label="Back to the canvas" size="xs" className="ms-auto" onClick={leave}>
          <X />
        </IconButton>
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
      <div className="bg-muted min-h-0 flex-1 overflow-auto">
        {board ? (
          // The frame's name strip sits above it; the gap leaves it room.
          <div className="relative mx-auto mt-10 mb-6" style={{ width: board.w }}>
            <CanvasFrame
              key={`${file}@${version ?? "missing"}`}
              file={file}
              board={board}
              zoom={1}
              at={ORIGIN}
              version={version}
              base={base}
              live
              visible
              selected={false}
              // The page is his to use: no shield over it.
              through
              pickOn={view.pickOn}
              epoch={0}
              onReport={onReport}
              onRest={nothing}
              onWiden={onWiden}
              onLink={onLink}
              onPick={onPick}
              onPointerDown={nothing}
            />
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
