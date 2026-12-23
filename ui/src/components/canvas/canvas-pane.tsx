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
 * any canvas gets its laid-out index with its ticket, and is read-only: what its frames find out
 * about their own size (a page widened to its content, a page frame's rested height) is kept
 * here while it is open, since it has nowhere to be saved (`lib/canvas/found.ts`).
 *
 * **Escape** steps out of Play or focus first (`play-view.tsx`); on the canvas itself it is the
 * column's, which puts a full-width canvas back beside the chat. It never closes the canvas.
 *
 * **Toward the chat.** While the pane is up it is what the next message says he is looking at
 * (`lib/canvas/view.ts`). Pick, a toolbar toggle, lets one click inside a live artboard put a
 * caption in the composer: the element's selector, size and words, made inert the way the
 * browser's pick makes them (`lib/browser-pick.ts`). One pick, then pick mode is off: while it
 * is on, any frame could post a pick, and a page's own script is not him clicking. The shell has
 * no capture of the window's own pixels, so the caption goes without a picture.
 *
 * **Tweaks** is a right-hand inspector for the selected artboard, when its component declares
 * props it can be tweaked by (`tweaks-panel.tsx`); **Play** opens the selected interactive
 * artboard, or where the canvas starts when none is selected.
 *
 * **Screens** is a left-hand list of every screen by page and row, with a search, and what leads
 * where (`screens-list.tsx`). It stays through Play, where choosing a screen plays it.
 */
import { useQuery } from "@tanstack/react-query";
import { Maximize2, Minimize2, MousePointerClick, PanelLeft, Play, Scan, SlidersHorizontal } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { CanvasBoard } from "@/components/canvas/canvas-board";
import { CanvasSwitcher } from "@/components/canvas/canvas-switcher";
import { PlayView } from "@/components/canvas/play-view";
import { ScreensList } from "@/components/canvas/screens-list";
import { TweaksPanel, controlsOf, useDataProps } from "@/components/canvas/tweaks-panel";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { IconButton } from "@/components/ui/icon-button";
import { usePrompt } from "@/components/ui/prompt";
import { activeComposer } from "@/lib/active-composer";
import { appendNote, noteFor } from "@/lib/browser-pick";
import {
  currentPage,
  fetchCanvas,
  fetchLinks,
  pageOfItem,
  presentIn,
  ticketFor,
  type CanvasIndex,
  type CanvasOp,
  type CanvasPage,
  type Ticket,
} from "@/lib/canvas/api";
import { isEmpty, newPage, useCanvasEdits } from "@/lib/canvas/edits";
import { startOf } from "@/lib/canvas/rows";
import { useCanvas, useCanvasView, type Picked } from "@/lib/canvas/store";
import { laidOut, remember, type Found } from "@/lib/canvas/found";
import { canvasGone, showingCanvas } from "@/lib/canvas/view";
import { useColumnWiden } from "@/lib/column";
import { canvasKey, useCanvasHost, useCanvasPanel, type AdhocCanvas, type CanvasFocus } from "@/lib/design/canvas-panel";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

export function CanvasPane({ host }: { host: string }) {
  const { canvas, asked, focus } = useCanvasHost(host);
  usePickGoesToTheComposer(host);
  if (!canvas) return null;
  if ("slug" in canvas) return <SavedCanvas key={canvas.slug} host={host} slug={canvas.slug} asked={asked} focus={focus} />;
  return <TemporaryView key={canvasKey(canvas)} host={host} adhoc={canvas.adhoc} asked={asked} focus={focus} />;
}

/** The caption a pick puts in the composer. */
function pickNote(picked: Picked): string {
  return noteFor(
    { selector: picked.selector, label: picked.text, tag: picked.tag, width: picked.rect.w, height: picked.rect.h, file: picked.file },
    "[from the canvas]",
  );
}

/**
 * A pick, as it lands in the store (from the board or Play), goes to the composer once, and pick
 * mode goes off. On the change, not the value: coming back to this tab finds the same pick in the
 * store, and it is not picked again.
 */
function usePickGoesToTheComposer(host: string) {
  useEffect(
    () =>
      useCanvas.subscribe((state, before) => {
        const picked = state.byHost[host]?.picked;
        if (!picked || picked === before.byHost[host]?.picked) return;
        state.setPickOn(host, false);
        const composer = activeComposer();
        if (composer) appendNote(composer, pickNote(picked));
      }),
    [host],
  );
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
  // Keyed by the view (`CanvasPane`), so another view starts with nothing found.
  const [found, setFound] = useState<Record<string, Found>>({});
  const onFound = useCallback((file: string, now: Found) => setFound((was) => remember(was, file, now)), []);
  const served = ticket?.index;
  const index = useMemo(() => (served ? laidOut(served, found) : null), [served, found]);
  if (error) return <Unavailable host={host} slug={null} message={`These designs can't be opened: ${error}`} />;
  if (!ticket || !served || !index) return <Unavailable host={host} slug={null} message="Opening the canvas…" />;
  return (
    <Shown
      host={host}
      slug={null}
      index={index}
      version=""
      files={presentIn(served)}
      base={ticket.base}
      asked={asked}
      focus={focus}
      onFound={onFound}
    />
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
  onFound,
}: ShownProps & {
  slug: string | null;
  index: CanvasIndex;
  version: string;
  files: Record<string, string> | null;
  base: string | null;
  /** A temporary view's: what a frame found out about its own size, to keep while it is open. */
  onFound?: (file: string, found: Found) => void;
}) {
  const view = useCanvasView(host);
  const page = currentPage(index, view.page);
  const [fitAsk, setFitAsk] = useState(0);
  const [centre, setCentre] = useState<{ file: string; n: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [tweaking, setTweaking] = useState(false);
  const body = useRef<HTMLDivElement | null>(null);
  const playing = view.mode !== "canvas";
  const title = index.title || "Canvas";
  const pageName = index.pages.length > 1 ? (index.pages.find((one) => one.id === page)?.name ?? "") : "";

  // What his next message says he is looking at, while this is on screen.
  useEffect(() => {
    showingCanvas(host, title, pageName);
  }, [host, title, pageName]);
  useEffect(() => () => canvasGone(host), [host]);

  // Play and focus put the board away; it comes back where he left it, not where a request that
  // opened the canvas once pointed.
  useEffect(() => {
    if (playing) setCentre(null);
  }, [playing]);

  // The one selected artboard: what Play and Tweaks act on.
  const one = view.selected.length === 1 ? view.selected[0] : null;
  const board = one ? index.boards[one] : undefined;
  const { data: declared } = useDataProps(slug, base, board ? one : null, one && files ? files[one] : undefined);
  const canTweak = !!slug && !!base && !!one && !!declared && controlsOf(declared).length > 0;
  const showTweaks = tweaking && canTweak && !playing;

  const list = useCanvas((state) => state.list);
  const { data: links } = useQuery({
    queryKey: keys.canvasLinks(slug ?? ""),
    queryFn: () => fetchLinks(slug ?? ""),
    enabled: !!slug,
    // While a changed file is read again, the last answer stands: the lines do not blink.
    placeholderData: (previous) => previous,
  });
  const commit = useCanvasEdits(slug, version);
  const start = startOf(index, page, view.selected);

  /** To a screen by name: Play moves to it, and the board shows it, on whichever page it is. */
  const jumps = useRef(0);
  const go = (file: string, at?: string) => {
    const store = useCanvas.getState();
    const to = index.boards[file];
    if (!to) return;
    // In a narrow column the list lies over the canvas, and so over what he just asked to see.
    const over = body.current?.querySelector("[data-screens]");
    if (over && getComputedStyle(over).position === "absolute") store.setList(false);
    if (playing) {
      store.setMode(host, view.mode, file, at);
      return;
    }
    store.setPage(host, pageOfItem(index, to) ?? "");
    store.select(host, [file]);
    // Below zero, so it is never a request's own number (`asked`).
    jumps.current -= 1;
    setCentre({ file, n: jumps.current });
  };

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

  const tools = (
    <>
      <IconButton
        label={view.pickOn ? "Stop picking" : "Pick an element to put in the chat"}
        pressed={view.pickOn}
        onClick={() => useCanvas.getState().setPickOn(host, !view.pickOn)}
      >
        <MousePointerClick />
      </IconButton>
      {!playing && start ? (
        <IconButton label="Play" onClick={() => useCanvas.getState().setMode(host, "play", start)}>
          <Play />
        </IconButton>
      ) : null}
      {!playing && canTweak ? (
        <IconButton label="Tweaks" pressed={showTweaks} onClick={() => setTweaking(!showTweaks)}>
          <SlidersHorizontal />
        </IconButton>
      ) : null}
    </>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <Chrome
        host={host}
        slug={slug}
        title={title}
        tools={tools}
        lead={
          <IconButton label="Screens" pressed={list} onClick={() => useCanvas.getState().setList(!list)}>
            <PanelLeft />
          </IconButton>
        }
        zoom={playing ? undefined : zoom}
        onFit={playing ? undefined : () => setFitAsk((n) => n + 1)}
      >
        {index.pages.length > 1 && !playing ? (
          <div role="tablist" aria-label="Pages" className="flex min-w-0 items-center gap-0.5 overflow-x-auto">
            {index.pages.map((one) => (
              <PageTab
                key={one.id}
                page={one}
                index={index}
                front={one.id === page}
                commit={slug ? commit : null}
                onOpen={(id) => useCanvas.getState().setPage(host, id)}
              />
            ))}
          </div>
        ) : null}
      </Chrome>
      <div ref={body} className="@container relative flex min-h-0 flex-1">
        {list ? (
          <ScreensList
            slug={slug}
            index={index}
            page={page}
            current={playing ? (view.file ?? null) : one}
            selected={playing ? [] : view.selected}
            links={links}
            onGo={go}
            onClose={() => useCanvas.getState().setList(false)}
          />
        ) : null}
        <div className="min-w-0 flex-1">
          {playing ? (
            <PlayView host={host} slug={slug} index={index} files={files} base={base} onFound={onFound} />
          ) : (
            <CanvasBoard
              host={host}
              slug={slug}
              version={version}
              index={index}
              files={files}
              base={base}
              fit={fitAsk}
              centre={centre}
              links={links?.links}
              epoch={asked}
              onFit={() => setFitAsk((n) => n + 1)}
              onZoom={setZoom}
              onFound={onFound}
            />
          )}
        </div>
        {showTweaks && slug && base && one && board ? (
          <TweaksPanel
            key={one}
            host={host}
            slug={slug}
            file={one}
            title={board.title || one}
            version={files?.[one] ?? ""}
            base={base}
            saved={board.props}
            frames={() => [
              ...(body.current?.querySelectorAll<HTMLIFrameElement>(`[data-file="${CSS.escape(one)}"] iframe`) ?? []),
            ]}
            onClose={() => setTweaking(false)}
          />
        ) : null}
      </div>
    </div>
  );
}

/** One page's tab. A right-click is where a page is renamed, added, or removed once empty. */
function PageTab({
  page,
  index,
  front,
  commit,
  onOpen,
}: {
  page: CanvasPage;
  index: CanvasIndex;
  front: boolean;
  /** Null on a temporary view, which has nowhere to keep a change. */
  commit: ((ops: CanvasOp[]) => Promise<void>) | null;
  /** Puts a page in front: this one, or one just added. */
  onOpen: (id: string) => void;
}) {
  const prompt = usePrompt();
  // Opened from the list or a link, it may be past the end of the strip.
  const button = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (front) button.current?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [front]);
  const tab = (
    <button
      ref={button}
      type="button"
      role="tab"
      aria-selected={front}
      onClick={() => onOpen(page.id)}
      className={cn(
        "text-ui-sm h-7 shrink-0 cursor-pointer rounded-md px-2 whitespace-nowrap transition-colors",
        front ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-accent hover:text-foreground",
      )}
    >
      {page.name}
    </button>
  );
  if (!commit) return tab;
  const rename = async () => {
    const name = await prompt({ title: "Rename the page", initial: page.name });
    if (name) await commit([{ op: "pages", do: "rename", page: { id: page.id, name } }]);
  };
  const add = async () => {
    const name = await prompt({ title: "New page", placeholder: "Round 2", confirmLabel: "Add" });
    if (!name) return;
    const made = newPage(index, name);
    await commit(made.ops);
    onOpen(made.id);
  };
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>{tab}</ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem onSelect={() => void rename()}>Rename…</ContextMenuItem>
        <ContextMenuItem onSelect={() => void add()}>New page…</ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuItem
          disabled={!isEmpty(index, page.id)}
          onSelect={() => void commit([{ op: "pages", do: "remove", page: { id: page.id } }])}
        >
          Remove
        </ContextMenuItem>
      </ContextMenuContent>
    </ContextMenu>
  );
}

function Chrome({
  host,
  slug,
  title,
  lead,
  tools,
  zoom,
  onFit,
  children,
}: {
  host: string;
  slug: string | null;
  title: string;
  /** The way into the list of screens, before the title. */
  lead?: ReactNode;
  /** Pick, Play and Tweaks, before the zoom. */
  tools?: ReactNode;
  zoom?: number;
  onFit?: () => void;
  children?: ReactNode;
}) {
  const wide = useColumnWiden((state) => state.wide[host] ?? false);
  const setWide = useColumnWiden((state) => state.setWide);
  return (
    <div className="border-border bg-background flex h-toolbar shrink-0 items-center gap-2 border-b px-2">
      {lead}
      <CanvasSwitcher host={host} slug={slug} title={title} />
      {children}
      <div className="ms-auto flex shrink-0 items-center gap-0.5">
        {tools}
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
