import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ReactNode, RefObject } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Download,
  FileAudio,
  FileCode2,
  FileImage,
  FileText,
  FileType2,
  FileVideo,
  X,
} from "lucide-react";
import { AnimatedDiagram } from "@/components/assistant-ui/animated-diagram";
import { MermaidDiagram } from "@/components/assistant-ui/mermaid-diagram";
import { CanvasFrame } from "@/components/canvas/canvas-frame";
import type { Candidate } from "@/lib/backend/brain";
import { ticketFor } from "@/lib/canvas/api";
import { copyText, formatSize } from "@/lib/files";
import { hasFlowScript } from "@/lib/flow-script";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import { Code } from "./code-block";
import { IconAction } from "./icon-action";
import { classify, looksBinary, looksMissing, looksTooBig, missingHint } from "./kinds";
import type { Kind } from "./kinds";
import { Markdown } from "./markdown";
import {
  AudioBody,
  HostActions,
  ImageBody,
  Loading,
  NeedsAnApp,
  NotHere,
  WhichOne,
  PdfBody,
  VideoBody,
} from "./media";

/* ── The viewer ─────────────────────────────────────────────────────────── */

type DocumentProps = {
  /** File name or path — decides how the body is rendered. */
  name: string;
  /** Heading. Defaults to the file's base name. */
  title?: string;
  /** `null` while loading. */
  content: string | null;
  error?: string;
  /** Set when the failure was "several files answer to that name" — see `AmbiguousPath`. */
  candidates?: Candidate[];
  /** Open one of them instead. Absent where the caller has no viewer to redirect. */
  onPick?: (path: string) => void;
  /** Extra chip beside the kind. */
  badge?: ReactNode;
  onDownload?: () => void;
  /** The project `name` belongs to, if any — a relative path only lands in the right
   *  folder when the request says which project it is relative *to*. Omit for anything
   *  that already lives in the global workspace root (a chat attachment, the file browser). */
  projectId?: number | null;
  /** Copy the file onto this machine and open it — or reveal it in the file manager.
   *  Absent for anything that isn't one of his sandbox files. */
  onOpenOnHost?: (reveal: boolean) => Promise<unknown>;
};

/** Opens a file the way you'd expect to read it — Markdown rendered (with a
 * Rendered/Source switch), code syntax-highlighted, everything else as plain
 * text — over the whole window. Shared by the Control Panel's file pages and anything else that
 * opens a file whole; pass `content: null` while it's still being fetched. A file opened from a chat
 * opens in the chat's column instead — `FileDocument` in its `panel` variant. */
export function FileViewer({
  open,
  onOpenChange,
  ...props
}: DocumentProps & {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  // Escape closes it. A Dialog gave this for free; a page has to say so, and a full-window
  // view you cannot dismiss from the keyboard is worse than the dialog it replaced.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // One Escape, one layer. The control panel also closes on Escape, from a listener on
      // `window` — and `document` bubbles to `window`, so without this the same keypress
      // shut the viewer *and* the panel behind it, which is how you lose your place in a
      // file list. The panel's own guard for "a dialog is open" cannot save it: closing
      // this flushes React synchronously, so the element it looks for is already gone by
      // the time it looks.
      event.stopPropagation();
      onOpenChange(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onOpenChange]);

  if (!open) return null;
  const heading = props.title || props.name.split("/").pop() || props.name;

  return (
    <div role="dialog" aria-modal="true" aria-label={heading} className="bg-background fixed inset-0 z-50 flex flex-col">
      <FileDocument {...props} variant="window" onClose={() => onOpenChange(false)} />
    </div>
  );
}

/** The icon a file's kind wears in a header or a tab. */
export function KindIcon({ name, className }: { name: string; className?: string }) {
  const kind = classify(name);
  const Icon =
    kind.type === "image"
      ? FileImage
      : kind.type === "video"
        ? FileVideo
        : kind.type === "audio"
          ? FileAudio
          : kind.type === "pdf"
            ? FileType2
            : kind.type === "code"
              ? FileCode2
              : FileText;
  return <Icon className={className} aria-hidden />;
}

/**
 * A file, read: a toolbar saying what it is and what can be done with it, and the file drawn
 * the way it reads best.
 *
 * Two variants of one component, so a file looks the same wherever it opens. `window` is the
 * full-window dialog's — the topmost bar in the window, so it takes over the title bar's jobs.
 * `panel` sits in a chat's column under its strip of open files: one 40px row, the path beside
 * the name rather than under it, and no close button of its own because its tab has one.
 */
export function FileDocument({
  variant,
  onClose,
  name,
  title,
  content,
  error,
  candidates,
  onPick,
  badge,
  onDownload,
  onOpenOnHost,
  projectId,
}: DocumentProps & {
  variant: "window" | "panel";
  /** The window variant's close button. */
  onClose?: () => void;
}) {
  const kind = classify(name);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<"rendered" | "source">("rendered");
  useEffect(() => setView("rendered"), [name]);
  const panel = variant === "panel";

  const media =
    kind.type === "image" ||
    kind.type === "pdf" ||
    kind.type === "video" ||
    kind.type === "audio";
  // An SVG is a picture and a document at once, so it gets the toggle: the markup is
  // frequently the thing being checked. A PNG has no source to show.
  //
  // A page belongs on this list for the same reason and was left off it when the kind was added,
  // which made the toggle for `.html` invisible and the source branch below unreachable: a file
  // he wrote could only ever be looked at running. That is the wrong default for the one kind
  // whose source is code someone may well want to read before trusting what it draws.
  const hasSource =
    kind.type === "markdown" ||
    kind.type === "diagram" ||
    kind.type === "page" ||
    kind.label === "SVG";

  const base = name.split("/").pop() || name;
  const heading = title || base;
  // The folder it is in, home-shortened — `~/Kith/app/src/`, not the account name again.
  const folder = name.includes("/")
    ? name.slice(0, name.lastIndexOf("/") + 1).replace(/^\/Users\/[^/]+/, "~").replace(/^\/home\/[^/]+/, "~")
    : "";
  const stats =
    content && !media
      ? `${content.split("\n").length.toLocaleString()} lines · ${formatSize(new Blob([content]).size)}`
      : "";

  const toggle =
    hasSource && content != null ? (
      <div role="group" aria-label="View" className={cn("bg-muted/70 inline-flex shrink-0 items-center rounded-md p-0.5 text-ui-sm", panel ? "h-6 text-ui-xs" : "h-7")}>
        {(["rendered", "source"] as const).map((v) => (
          <button
            key={v}
            type="button"
            aria-pressed={view === v}
            onClick={() => setView(v)}
            className={cn(
              "h-full rounded-[5px] px-2 capitalize transition-colors",
              view === v
                ? "bg-background text-foreground font-medium shadow-xs"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {v}
          </button>
        ))}
      </div>
    ) : null;

  const actions = (
    <>
      {content != null ? <IconAction label="Copy contents" onClick={() => copyText(content)} copyIcon /> : null}
      {onOpenOnHost ? <HostActions onOpenOnHost={onOpenOnHost} /> : null}
      {onDownload ? <IconAction label="Download" onClick={onDownload} icon={<Download />} /> : null}
    </>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      {panel ? (
        /* A breadcrumb rather than a second title: the tab above already names the file, so this
           row says where it is — the folder muted, the name in ink — and holds what can be done
           with it. Cut at its start when it does not fit, where a path is least useful. */
        <div className="border-border flex h-8 shrink-0 items-center gap-2 border-b ps-3.5 pe-1.5">
          <span className="min-w-0 flex-1 truncate text-left font-mono text-ui-xs" dir="rtl" title={name}>
            <bdi>
              <span className="text-muted-foreground/80">{folder}</span>
              <span className="text-foreground">{base}</span>
            </bdi>
          </span>
          {toggle}
          <div className="flex shrink-0 items-center">{actions}</div>
        </div>
      ) : (
        /* The topmost bar in the window while this is open, so it takes over the title bar's
           jobs: draggable, and holding a gap where the traffic lights are drawn. */
        <div className="window-drag-region window-controls-gap border-border bg-titlebar flex h-[45px] shrink-0 items-center gap-3 border-b pe-3">
          <KindIcon name={name} className="text-muted-foreground size-4 shrink-0" />
          <div className="flex min-w-0 flex-1 items-baseline gap-2.5">
            <h2 className="shrink-0 truncate text-ui font-semibold">{heading}</h2>
            <span className="bg-muted text-muted-foreground shrink-0 rounded px-1.5 py-px text-ui-xs font-medium">
              {kind.label}
            </span>
            {badge}
            {heading !== base || name.includes("/") ? (
              <span className="text-muted-foreground min-w-0 truncate font-mono text-ui-xs">{name}</span>
            ) : null}
            {stats ? <span className="text-muted-foreground/80 shrink-0 text-ui-xs tabular-nums">{stats}</span> : null}
          </div>
          {toggle}
          <div className="flex shrink-0 items-center gap-0.5">
            {actions}
            {onClose ? <IconAction label="Close" onClick={onClose} icon={<X />} /> : null}
          </div>
        </div>
      )}

      {/* body — a container, so what it draws answers to its own width rather than the window's:
          the outline beside a document belongs beside it in a full window and not in a column. */}
      <div ref={bodyRef} className="bg-background @container min-h-0 flex-1 overflow-auto">
        {media && view === "rendered" ? (
          // Shown as itself, from its own bytes — so `content` and `error` are not
          // consulted at all. The three callers skip the text fetch for these
          // (`showsAsMedia`), and a picture that arrived as a failed UTF-8 decode is
          // exactly how a screenshot used to be reported as needing another application.
          kind.type === "pdf" ? (
            <PdfBody path={name} projectId={projectId} />
          ) : kind.type === "video" ? (
            <VideoBody path={name} projectId={projectId} />
          ) : kind.type === "audio" ? (
            <AudioBody path={name} projectId={projectId} />
          ) : (
            <ImageBody path={name} alt={base} projectId={projectId} />
          )
        ) : error && looksBinary(error) ? (
          // Not an error — an xlsx simply isn't text, and saying so in red while
          // hiding the useful action in a 16px icon was the wrong way round.
          <NeedsAnApp name={base} onOpenOnHost={onOpenOnHost} />
        ) : error && looksTooBig(error) ? (
          // Also not an error. A file past the read limit is a file that exists and is fine;
          // the only thing that cannot happen is reading it *here*. It used to be a red line
          // quoting two byte counts, which is the least actionable way to say so.
          <NeedsAnApp
            name={base}
            onOpenOnHost={onOpenOnHost}
            because="It's too big to read in here"
          />
        ) : error && candidates?.length ? (
          // Answerable, so it is offered as an answer. Ahead of `looksMissing` because the
          // ambiguous message does not start "there's no" and must not fall through to the
          // plain line that used to print it — see `WhichOne`.
          <WhichOne name={base} candidates={candidates} onPick={onPick} />
        ) : error && looksMissing(error) ? (
          // Also not an error, and the one that was still being shown as one. Reached by design
          // rather than by accident — every path-shaped thing he writes opens here, existing or
          // not — so it is a state with a panel, not a red line quoting a path nobody clicked.
          <NotHere name={base} hint={missingHint(error)} />
        ) : error ? (
          <p className="text-destructive p-5 text-sm">{error}</p>
        ) : content == null ? (
          <Loading label="Reading it…" />
        ) : (
          <FileBody name={name} kind={kind} content={content} view={view} scroller={bodyRef} projectId={projectId} compact={panel} />
        )}
      </div>
      {panel && stats ? (
        <div className="border-border text-muted-foreground/80 flex h-6 shrink-0 items-center gap-2 border-t px-3.5 text-ui-xs tabular-nums">
          <span>{kind.label}</span>
          <span aria-hidden>·</span>
          <span>{stats}</span>
        </div>
      ) : null}
    </div>
  );
}

function FileBody({
  name,
  kind,
  content,
  view,
  scroller,
  projectId = null,
  compact = false,
}: {
  /** Its path: a page is drawn from the file itself, not from `content`. */
  name: string;
  kind: Kind;
  content: string;
  view: "rendered" | "source";
  scroller: RefObject<HTMLDivElement | null>;
  projectId?: number | null;
  /** Drawn in a column rather than a window: less margin around the document. */
  compact?: boolean;
}) {
  const pad = compact ? "px-5 py-4" : "px-6 py-6";
  if (!content.trim()) return <p className="p-5 text-sm text-muted-foreground">(empty file)</p>;
  // An SVG viewed as source. Highlighted as XML, which is what it is — the fallback `<pre>`
  // would show a wall of undifferentiated angle brackets.
  if (kind.type === "image") return <Code code={content} language="xml" numbered />;
  if (kind.type === "markdown" && view === "rendered") {
    const headings = outlineOf(content);
    return (
      <div className={cn("mx-auto flex max-w-[68rem] items-start gap-8", pad)}>
        {/* The prose keeps its measure and the width goes to navigation instead. A wide
            window was leaving a stark empty margin beside a 48rem column — the answer to
            "use the space" on a document is not longer lines, which are harder to read,
            it is a way to move around the document. Hidden below 64rem of *its own* width —
            a container query, so it shows in a full window and not in a chat's column — and below three headings, where a list of two is not an
            outline. */}
        {headings.length >= 3 ? <Outline headings={headings} scroller={scroller} /> : null}
        <div className="min-w-0 max-w-[48rem] flex-1">
          <Markdown>{content}</Markdown>
        </div>
      </div>
    );
  }
  if (kind.type === "markdown") return <Code code={content} language="markdown" numbered />;
  // An .html file is a thing to look at, so it is drawn — in the canvas's own sealed frame, so a
  // screen looks the same here as it does on a canvas. The source is one toggle away.
  if (kind.type === "page" && view === "rendered") {
    return <PageFrame path={name} content={content} projectId={projectId} compact={compact} />;
  }
  if (kind.type === "page") return <Code code={content} language="xml" numbered />;
  // A .mmd is a picture written down, so the picture is the default and the source is the
  // toggle — the same call the SVG beside it already makes.
  if (kind.type === "diagram" && view === "rendered") {
    // And if it carries a `flow:` script, the picture moves — the same fence in a reply and in a
    // file are the same drawing, and one of them animating would be the surprise.
    const source = <Code code={content} language="markdown" numbered />;
    return (
      <div className={cn("mx-auto max-w-[68rem]", pad)}>
        {hasFlowScript(content) ? (
          <AnimatedDiagram
            code={content}
            still={<MermaidDiagram code={content} fallback={source} bare />}
          />
        ) : (
          <MermaidDiagram code={content} fallback={source} />
        )}
      </div>
    );
  }
  if (kind.type === "diagram") return <Code code={content} language="markdown" numbered />;
  if (kind.type === "code") return <Code code={content} language={kind.lang} numbered />;
  return (
    <pre className="mx-auto max-w-[80rem] overflow-x-auto whitespace-pre-wrap break-words p-5 font-mono text-ui leading-relaxed">
      {content}
    </pre>
  );
}

/** One heading in a markdown file: its depth and its text, in document order. */
type Heading = { depth: number; text: string };

/**
 * The headings of a markdown file, read from the source.
 *
 * Fenced code is skipped, which is the whole reason this is a loop and not one regex: a
 * shell block with a `# comment` in it would otherwise become a chapter of the document.
 * Inline markdown is stripped so "The **big** idea" reads as "The big idea".
 */
function outlineOf(markdown: string): Heading[] {
  const found: Heading[] = [];
  let fenced = false;
  for (const line of markdown.split("\n")) {
    if (/^\s*(```|~~~)/.test(line)) {
      fenced = !fenced;
      continue;
    }
    if (fenced) continue;
    const match = /^(#{1,4})\s+(.+?)\s*#*\s*$/.exec(line);
    if (!match) continue;
    const text = match[2]
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/[*_]([^*_]+)[*_]/g, "$1")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .trim();
    if (text) found.push({ depth: match[1].length, text });
  }
  return found;
}

/**
 * Where you are in the document, and how to get somewhere else in it.
 *
 * Scrolling is done by *position*, not by anchor ids. Ids would have to be generated on
 * both sides — slugged from the source here and from the rendered children there — and the
 * two disagree the moment a heading contains inline markdown or two headings share a name.
 * Counting heading elements in the rendered body cannot drift: each heading line renders
 * exactly one heading element, in the same order the source lists them.
 *
 * The active item is tracked on scroll, because an outline that does not know where you are
 * is a table of contents, and the point of one of these is telling you where you got to.
 */
function Outline({
  headings,
  scroller,
}: {
  headings: Heading[];
  scroller: RefObject<HTMLDivElement | null>;
}) {
  const [active, setActive] = useState(0);

  useEffect(() => {
    const box = scroller.current;
    if (!box) return;
    const onScroll = () => {
      const marks = box.querySelectorAll("h1, h2, h3, h4");
      const top = box.getBoundingClientRect().top;
      let current = 0;
      marks.forEach((mark, index) => {
        // A heading counts as reached once its top passes a little below the viewport's
        // top edge — not at exactly 0, or the heading you just scrolled to flickers
        // between itself and the one above it.
        if (mark.getBoundingClientRect().top - top < 80) current = index;
      });
      setActive(current);
    };
    onScroll();
    box.addEventListener("scroll", onScroll, { passive: true });
    return () => box.removeEventListener("scroll", onScroll);
  }, [scroller, headings]);

  const go = (index: number) => {
    const box = scroller.current;
    const mark = box?.querySelectorAll<HTMLElement>("h1, h2, h3, h4")[index];
    if (!box || !mark) return;
    // A plain scrollTop assignment, and deliberately no smooth scrolling of either kind.
    //
    // `scrollIntoView({behavior: "smooth"})` did nothing at all when I tried it — not
    // instant, nothing. So I moved the animation to CSS instead, and that was worse: with
    // `scroll-behavior: smooth` on the container, this assignment *also* routes through the
    // same animation path and is swallowed too. Both were verified failing in a real
    // browser, and either can be turned off under the reader's own motion settings. A
    // jump-to-heading that silently does not jump is a broken feature; one that does not
    // animate is a working feature that is slightly less pretty.
    //
    // Measured against the scroller itself rather than through `offsetTop`, whose answer
    // depends on which ancestor happens to be positioned — the dialog root in a window, but
    // something else entirely in a chat's column. The extra few pixels stop the heading
    // sitting flush against the top edge.
    box.scrollTop += mark.getBoundingClientRect().top - box.getBoundingClientRect().top - 12;
  };

  return (
    <nav aria-label="Outline" className="sticky top-0 hidden w-52 shrink-0 self-start @5xl:block">
      <p className="text-muted-foreground/50 mb-2 text-ui-2xs font-medium tracking-wide uppercase">
        In this file
      </p>
      <ul className="border-border/50 space-y-0.5 border-s">
        {headings.map((heading, index) => (
          <li key={`${index}-${heading.text}`}>
            <button
              type="button"
              onClick={() => go(index)}
              className={cn(
                "-ms-px block w-full border-s-2 py-0.5 pe-1 text-left text-ui-sm leading-snug transition-colors",
                index === active
                  ? "border-kith text-foreground"
                  : "text-muted-foreground/70 hover:text-foreground border-transparent",
              )}
              // Depth as indentation, so the shape of the document is visible at a glance
              // rather than being a flat list of every heading in it.
              style={{ paddingInlineStart: `${(heading.depth - 1) * 0.6 + 0.6}rem` }}
            >
              {heading.text}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/* ── A page ─────────────────────────────────────────────────────────────── */

const ORIGIN = { x: 0, y: 0 };
const nothing = () => {};

/** A cheap fingerprint of the text: a page frame loads the file by URL, so an edit has to change
 *  the URL for the frame to show it. */
function versionOf(text: string): string {
  let hash = 5381;
  for (let at = 0; at < text.length; at++) hash = (hash * 33) ^ text.charCodeAt(at);
  return `${text.length}.${(hash >>> 0).toString(36)}`;
}

/** The width a box has to draw in, kept current as the column is resized. */
function useWidth(ref: RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => setWidth(node.getBoundingClientRect().width);
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(node);
    return () => watch.disconnect();
  }, [ref]);
  return width;
}

/**
 * A page, drawn the way the canvas draws it: one sealed frame (`CanvasFrame`), from a temporary
 * view of this one file (an ad-hoc ticket), fitted to the column's width and as tall as the page.
 * Its scripts run, inside the sandbox. A page an ad-hoc view may not open (in a hidden folder, or
 * Kith's data folder) is shown as its source, with the reason.
 */
function PageFrame({ path, content, projectId, compact }: { path: string; content: string; projectId: number | null; compact: boolean }) {
  const project = projectId ?? null;
  const ticket = useQuery({
    queryKey: keys.canvasTicket(`file:${path}`, project),
    queryFn: () => ticketFor({ files: [path], project }),
    staleTime: Infinity,
    // A page that may not be drawn is refused the same way the second time: show its source now.
    retry: false,
  });
  const box = useRef<HTMLDivElement | null>(null);
  const width = useWidth(box);
  // The frame grows to the page's height; it says so once that height has rested. A page that
  // declares no size is 1440 wide and widens once to content wider than that (F2), up to 2560.
  const [tall, setTall] = useState<number | null>(null);
  const [wide, setWide] = useState<number | null>(null);
  const version = versionOf(content);
  useEffect(() => setTall(null), [version]);
  useEffect(() => setWide(null), [path]);

  if (ticket.isError) {
    return (
      <div>
        <p className="text-muted-foreground border-border border-b px-5 py-2 text-ui-xs">
          This page can't be drawn here: {ticket.error instanceof Error ? ticket.error.message : String(ticket.error)}
        </p>
        <Code code={content} language="xml" numbered />
      </div>
    );
  }
  const file = ticket.data?.index?.order[0];
  // Its size is the one the file declares (`$preview`, `data-k-frame`: a phone file is phone
  // width), as the ticket's index sizes it, else 1440 wide.
  const served = file ? ticket.data?.index?.boards[file] : undefined;
  const board = served && wide !== null && served.widens ? { ...served, w: Math.max(served.w, wide), widens: false } : served;
  // Fitted to the width, never past 1:1; as wide as it says until the column has been measured.
  const zoom = board && width > 0 ? Math.min(1, width / board.w) : 1;
  return (
    // Room above for the frame's name strip, which says when the page did not draw.
    <div className={cn("pt-9", compact ? "px-5 pb-4" : "px-6 pb-6")}>
      <div ref={box}>
        {ticket.data && file && board ? (
          <div className="relative mx-auto" style={{ width: board.w * zoom, height: (tall ?? board.h) * zoom }}>
            <CanvasFrame
              key={version}
              file={file}
              board={{ ...board, expand: "fill" }}
              zoom={zoom}
              at={ORIGIN}
              version={version}
              base={ticket.data.base}
              live
              visible
              selected={false}
              // The page is his to use: no shield over it.
              through
              pickOn={false}
              epoch={0}
              onRest={(_, height) => setTall(height)}
              onWiden={(_, to) => setWide((was) => was ?? to)}
              onLink={nothing}
              onPick={nothing}
              onPointerDown={nothing}
            />
          </div>
        ) : (
          <Loading label="Drawing it…" />
        )}
      </div>
    </div>
  );
}
