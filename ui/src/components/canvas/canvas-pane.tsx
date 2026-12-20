/**
 * The canvas, as the chat's column shows it: a thin chrome over the board.
 *
 * The chrome answers four questions, once each: which canvas this is (and the way to another),
 * which page, how far in, and how wide. Title and switcher are one control; page tabs show only
 * when there is more than one page; then the zoom, fit, and full width.
 *
 * **Where the data comes from.** A saved canvas is read whole (`keys.canvas(slug)`), and read
 * again when Kith changes it (the `canvas` change kind), so nothing here polls. Its frames load
 * under one ticket, asked for once each time the pane opens it. A temporary view of pages outside
 * any canvas gets its laid-out index with its ticket, and is read-only.
 *
 * **Escape** steps out of Play or focus first; on the canvas itself it is the column's, which
 * puts a full-width canvas back beside the chat. It never closes the canvas.
 */
import { useQuery } from "@tanstack/react-query";
import { Maximize2, Minimize2, Scan } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { CanvasBoard } from "@/components/canvas/canvas-board";
import { CanvasSwitcher } from "@/components/canvas/canvas-switcher";
import { IconButton } from "@/components/ui/icon-button";
import { currentPage, fetchCanvas, pageOfItem, ticketFor, type CanvasIndex, type Ticket } from "@/lib/canvas/api";
import { useCanvas, useCanvasView } from "@/lib/canvas/store";
import { useColumnWiden } from "@/lib/column";
import { canvasKey, useCanvasHost, useCanvasPanel, type AdhocCanvas, type CanvasFocus } from "@/lib/design/canvas-panel";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

export function CanvasPane({ host }: { host: string }) {
  const { canvas, asked, focus } = useCanvasHost(host);
  useEscapeLeavesPlay(host);
  if (!canvas) return null;
  if ("slug" in canvas) return <SavedCanvas key={canvas.slug} host={host} slug={canvas.slug} asked={asked} focus={focus} />;
  return <TemporaryView key={canvasKey(canvas)} host={host} adhoc={canvas.adhoc} asked={asked} focus={focus} />;
}

/** Play and focus are a step in from the canvas; Escape takes that step back, and nothing else. */
function useEscapeLeavesPlay(host: string) {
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

/** One ticket for this pane's frames, asked for when it opens the canvas. */
function useTicket(ask: () => Promise<Ticket>): { ticket?: Ticket; error?: string } {
  const [state, setState] = useState<{ ticket?: Ticket; error?: string }>({});
  useEffect(() => {
    let current = true;
    ask().then(
      (ticket) => current && setState({ ticket }),
      (error: unknown) => current && setState({ error: error instanceof Error ? error.message : String(error) }),
    );
    return () => {
      current = false;
    };
    // Once per mount: the pane is keyed by the canvas it shows.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return state;
}

interface ShownProps {
  host: string;
  asked: number;
  focus?: CanvasFocus;
}

function SavedCanvas({ host, slug, asked, focus }: ShownProps & { slug: string }) {
  const { data, error } = useQuery({ queryKey: keys.canvas(slug), queryFn: () => fetchCanvas(slug) });
  const { ticket, error: refused } = useTicket(() => ticketFor(slug));
  // A refetch that fails keeps the canvas it has: only a canvas never had, or no ticket for its
  // frames, is one that can't be opened.
  if (refused || (error && !data))
    return <Unavailable host={host} slug={slug} message={`This canvas can't be opened: ${refused ?? (error as Error).message}`} />;
  if (!data) return <Unavailable host={host} slug={slug} message="Opening the canvas…" />;
  return (
    <Shown
      host={host}
      slug={slug}
      index={data.index}
      version={data.version}
      files={data.files}
      base={ticket?.base ?? null}
      asked={asked}
      focus={focus}
    />
  );
}

function TemporaryView({ host, adhoc, asked, focus }: ShownProps & { adhoc: AdhocCanvas }) {
  const { ticket, error } = useTicket(() =>
    ticketFor({ files: adhoc.files.map((one) => one.file), project: adhoc.project, title: adhoc.title }),
  );
  if (error) return <Unavailable host={host} slug={null} message={`These designs can't be opened: ${error}`} />;
  if (!ticket?.index) return <Unavailable host={host} slug={null} message="Opening the canvas…" />;
  return (
    <Shown host={host} slug={null} index={ticket.index} version="" files={null} base={ticket.base} asked={asked} focus={focus} />
  );
}

/** A pane with nothing to draw yet, or nothing it can draw: the switcher stays, so another can be opened. */
function Unavailable({ host, slug, message }: { host: string; slug: string | null; message: string }) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <Chrome host={host} slug={slug} title="Canvas" />
      <div className="text-muted-foreground text-ui bg-muted grid flex-1 place-items-center px-6 text-center">{message}</div>
    </div>
  );
}

function Shown({
  host,
  slug,
  index,
  version,
  files,
  base,
  asked,
  focus,
}: ShownProps & { slug: string | null; index: CanvasIndex; version: string; files: Record<string, string> | null; base: string | null }) {
  const view = useCanvasView(host);
  const page = currentPage(index, view.page);
  const [fitAsk, setFitAsk] = useState(0);
  const [centre, setCentre] = useState<{ file: string; n: number } | null>(null);
  const [zoom, setZoom] = useState(1);

  // Where the request that opened it wanted his view. A file Kith has only just written may not
  // be in the index yet: the request waits for the canvas to come back with it.
  useEffect(() => {
    if (!focus) return;
    const store = useCanvas.getState();
    if ("page" in focus) {
      if (!index.pages.some((one) => one.id === focus.page)) return;
      store.setPage(host, focus.page);
      setFitAsk((n) => n + 1);
    } else {
      const board = index.boards[focus.file];
      if (!board) return;
      store.setPage(host, pageOfItem(index, board) ?? "");
      store.select(host, [focus.file]);
      setCentre({ file: focus.file, n: asked });
      if (focus.play) store.setMode(host, "play", focus.file);
    }
    useCanvasPanel.getState().takeFocus(host);
  }, [focus, asked, index, host]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <Chrome host={host} slug={slug} title={index.title || "Canvas"} zoom={zoom} onFit={() => setFitAsk((n) => n + 1)}>
        {index.pages.length > 1 ? (
          <div role="tablist" aria-label="Pages" className="flex min-w-0 items-center gap-0.5 overflow-x-auto">
            {index.pages.map((one) => (
              <button
                key={one.id}
                type="button"
                role="tab"
                aria-selected={one.id === page}
                onClick={() => useCanvas.getState().setPage(host, one.id)}
                className={cn(
                  "text-ui-sm h-7 shrink-0 cursor-pointer rounded-md px-2 whitespace-nowrap transition-colors",
                  one.id === page ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-accent hover:text-foreground",
                )}
              >
                {one.name}
              </button>
            ))}
          </div>
        ) : null}
      </Chrome>
      <div className="min-h-0 flex-1">
        <CanvasBoard
          host={host}
          slug={slug}
          version={version}
          index={index}
          files={files}
          base={base}
          fit={fitAsk}
          centre={centre}
          epoch={asked}
          onZoom={setZoom}
        />
      </div>
    </div>
  );
}

function Chrome({
  host,
  slug,
  title,
  zoom,
  onFit,
  children,
}: {
  host: string;
  slug: string | null;
  title: string;
  zoom?: number;
  onFit?: () => void;
  children?: ReactNode;
}) {
  const wide = useColumnWiden((state) => state.wide[host] ?? false);
  const setWide = useColumnWiden((state) => state.setWide);
  return (
    <div className="border-border bg-background flex h-toolbar shrink-0 items-center gap-2 border-b px-2">
      <CanvasSwitcher host={host} slug={slug} title={title} />
      {children}
      <div className="ms-auto flex shrink-0 items-center gap-0.5">
        {zoom !== undefined ? (
          <span className="text-muted-foreground text-ui-xs w-10 pe-1 text-right tabular-nums">{Math.round(zoom * 100)}%</span>
        ) : null}
        {onFit ? (
          <IconButton label="Fit the page" onClick={onFit}>
            <Scan />
          </IconButton>
        ) : null}
        {host.startsWith("chat:") ? (
          <IconButton
            label={wide ? "Put the canvas back beside the chat" : "Canvas full width"}
            pressed={wide}
            onClick={() => setWide(host, !wide)}
          >
            {wide ? <Minimize2 /> : <Maximize2 />}
          </IconButton>
        ) : null}
      </div>
    </div>
  );
}
