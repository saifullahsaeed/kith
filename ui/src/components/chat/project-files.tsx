/**
 * Files, beside a chat: the project's folder, and the files open from it — in one place.
 *
 * The column used to show the folder and nothing else: clicking a file in it, or a path in a
 * reply, threw a dialog over the whole window, which hid the chat the file was mentioned in and
 * forgot every other file you had just looked at. Now the Files tab is a small editor's side
 * panel. A strip across the top holds the folder and every file open in this chat; clicking a
 * file — here, in a reply, a tool card or a diff — opens it in that strip and shows it under it;
 * closing it puts its neighbour (or the folder) back.
 *
 * Which files are open lives in `lib/file-panel`, keyed by the chat tab, because the column
 * mounts only the tab on screen and switching to Activity and back must not lose them.
 *
 * Every folder is the same `keys.workspace(path)` listing the Files page and the search palette
 * read, and every open file is read under `workspace` too: his writes invalidate that family, so
 * the tree *and* the file in front of you follow him as he works.
 */
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Copy, ExternalLink, FolderOpen, FolderTree, FolderX, RefreshCw, X } from "lucide-react";

import { useFolder } from "@/components/control-panel/files-data";
import { EntryIcon } from "@/components/control-panel/files-preview";
import { homeShort, joinPath, modifiedLabel, sortEntries, visibleEntries } from "@/components/control-panel/library";
import { FileDocument, KindIcon, skipTextRead } from "@/components/files";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuLabel,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { IconButton } from "@/components/ui/icon-button";
import { fetchConversation } from "@/lib/backend";
import { AmbiguousPath, fetchProjects, fetchWorkspaceFile, type WorkspaceEntry } from "@/lib/backend/brain";
import { useFileHost, useFilePanel, useFileStack, useOpenFile, type OpenFile } from "@/lib/file-panel";
import { copyText, formatSize, openOnHost, openWorkspaceFile, useFileProject, useFileViewer } from "@/lib/files";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/** The folders left open in each project, so switching tabs — which unmounts the column — and
 *  back finds the tree the way you left it. Keyed by folder, not by chat: two chats on one project
 *  are looking at one tree. */
const OPEN = new Map<string, Set<string>>();

const HIDDEN_KEY = "kith.companion.files.hidden";

function readHidden(): boolean {
  try {
    return localStorage.getItem(HIDDEN_KEY) === "true";
  } catch {
    return false;
  }
}

export function ProjectFiles({ conversationId }: { conversationId: string }) {
  /* Which project the chat is in. A cache read and never a fetch, for the reason `WorkPanel`
   * gives: the record is the transcript, and the pane beside this has already loaded it. Pending
   * until it lands, which is not the same answer as "no project". */
  const { data: detail } = useQuery({
    queryKey: keys.conversation(conversationId),
    queryFn: () => fetchConversation(conversationId),
    enabled: false,
  });
  /* The project a relative path is read against — the chat's, or until its record is in, the
   * one the window is on (the same answer the dialog used). */
  const windowProject = useFileProject((state) => state.projectId);
  const projectId = detail ? (detail.projectId ?? null) : windowProject;

  const host = useFileHost();
  const stack = useFileStack(host?.host ?? "");
  const active = host ? stack.files.find((one) => one.path === stack.active) : undefined;

  return (
    <section aria-label="Files" className="flex h-full min-h-0 flex-col">
      {host ? <OpenStrip host={host.host} files={stack.files} active={stack.active} projectId={projectId} /> : null}
      {/* The folder stays mounted while a file is in front, so going back to it finds it scrolled
          where you left it rather than at the top. */}
      <div className={cn("min-h-0 flex-1", active && "hidden")}>
        <Folder detail={detail} activePath={active?.resolved ?? active?.path} />
      </div>
      {host && active ? (
        <div className="min-h-0 flex-1">
          <OpenDocument key={active.path} host={host.host} file={active} projectId={projectId} />
        </div>
      ) : null}
    </section>
  );
}

/* ── The strip of open files ──────────────────────────────────────────── */

/**
 * The folder, then each open file — the editor's tab strip, at the column's scale.
 *
 * Underlined rather than filled: the column's own row above it is already a row of filled pills,
 * and two rows of the same device read as one control. Middle-click closes a file, as it does in
 * every editor and browser.
 */
function OpenStrip({
  host,
  files,
  active,
  projectId,
}: {
  host: string;
  files: OpenFile[];
  active: string | null;
  projectId: number | null;
}) {
  const show = useFilePanel((state) => state.show);
  const close = useFilePanel((state) => state.close);
  const closeAll = useFilePanel((state) => state.closeAll);
  const strip = useRef<HTMLDivElement | null>(null);

  // The file brought forward is scrolled into view — a link followed from a reply may be the
  // twelfth tab.
  useEffect(() => {
    strip.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [active, files.length]);

  return (
    <div className="border-border bg-sidebar flex h-strip shrink-0 items-stretch border-b">
      <div
        ref={strip}
        role="tablist"
        aria-label="Open files"
        className="flex min-w-0 flex-1 items-stretch overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {/* Pinned at the start of the strip, so going back to the folder is never a scroll away. */}
        <StripTab
          selected={active == null}
          onSelect={() => show(host, null)}
          title="The project's folder"
          className="bg-sidebar border-border sticky start-0 z-10 border-e"
        >
          <FolderTree className="size-3.5 shrink-0" aria-hidden />
          <span>Folder</span>
        </StripTab>
        {files.map((file) => {
          const shown = file.resolved ?? file.path;
          const name = shown.split("/").pop() || shown;
          return (
            <ContextMenu key={file.path}>
              <ContextMenuTrigger asChild>
                <StripTab
                  selected={active === file.path}
                  onSelect={() => show(host, file.path)}
                  onClose={() => close(host, file.path)}
                  title={shown}
                >
                  <KindIcon name={shown} className="size-3.5 shrink-0 opacity-70" />
                  <span className="truncate">{name}</span>
                </StripTab>
              </ContextMenuTrigger>
              <ContextMenuContent className="w-56">
                <ContextMenuLabel className="font-mono">{name}</ContextMenuLabel>
                <ContextMenuItem icon={<X className="size-3.5" />} onSelect={() => close(host, file.path)}>
                  Close
                </ContextMenuItem>
                <ContextMenuItem
                  onSelect={() => {
                    for (const other of files) if (other.path !== file.path) close(host, other.path);
                  }}
                  disabled={files.length < 2}
                >
                  Close others
                </ContextMenuItem>
                <ContextMenuItem onSelect={() => closeAll(host)}>Close all</ContextMenuItem>
                <ContextMenuSeparator />
                <ContextMenuItem icon={<Copy className="size-3.5" />} onSelect={() => void copyText(shown)}>
                  Copy path
                </ContextMenuItem>
                <ContextMenuItem
                  icon={<ExternalLink className="size-3.5" />}
                  onSelect={() => void openWorkspaceFile(file.path, false, projectId).catch(() => {})}
                >
                  Open in another app
                </ContextMenuItem>
              </ContextMenuContent>
            </ContextMenu>
          );
        })}
      </div>
      {files.length ? (
        <div className="flex shrink-0 items-center px-1">
          <IconButton size="xs" label="Close all files" onClick={() => closeAll(host)}>
            <X />
          </IconButton>
        </div>
      ) : null}
    </div>
  );
}

function StripTab({
  selected,
  onSelect,
  onClose,
  title,
  children,
  className,
  ...rest
}: {
  selected: boolean;
  onSelect: () => void;
  onClose?: () => void;
  title: string;
  children: React.ReactNode;
} & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      {...rest}
      role="tab"
      aria-selected={selected}
      tabIndex={selected ? 0 : -1}
      title={title}
      onClick={onSelect}
      onAuxClick={(event) => {
        if (event.button === 1 && onClose) {
          event.preventDefault();
          onClose();
        }
      }}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect();
        } else if ((event.key === "Delete" || event.key === "Backspace") && onClose) {
          event.preventDefault();
          onClose();
        }
      }}
      className={cn(
        "group/strip relative flex max-w-[180px] shrink-0 cursor-default items-center gap-1.5 ps-3 text-ui-sm whitespace-nowrap transition-colors select-none",
        onClose ? "pe-1.5" : "pe-3",
        "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none focus-visible:ring-inset",
        selected ? "text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-accent/40",
        className,
      )}
    >
      {children}
      {onClose ? (
        <button
          type="button"
          tabIndex={-1}
          aria-label={`Close ${title}`}
          onClick={(event) => {
            event.stopPropagation();
            onClose();
          }}
          className={cn(
            "hover:bg-accent flex size-[18px] shrink-0 items-center justify-center rounded transition-opacity",
            selected ? "opacity-70 hover:opacity-100" : "opacity-0 group-hover/strip:opacity-70 hover:opacity-100",
          )}
        >
          <X className="size-3" aria-hidden />
        </button>
      ) : null}
      {selected ? <span aria-hidden className="bg-foreground/80 absolute inset-x-2 bottom-0 h-[2px] rounded-full" /> : null}
    </div>
  );
}

/* ── One open file ────────────────────────────────────────────────────── */

/**
 * A file, read and drawn in the column.
 *
 * Read under `workspace` — the family his writes invalidate — so a file he edits while you are
 * reading it updates in place. No retry: "not text", "too big" and "several files have that name"
 * are answers, not faults. A picture or a PDF is drawn from its own bytes, so it skips the read.
 */
function OpenDocument({ host, file, projectId }: { host: string; file: OpenFile; projectId: number | null }) {
  const resolve = useFilePanel((state) => state.resolve);
  const replace = useFilePanel((state) => state.replace);
  const media = skipTextRead(file.path);
  const read = useQuery({
    queryKey: [...keys.workspaceFile(file.path), projectId] as const,
    queryFn: () => fetchWorkspaceFile(file.path, projectId),
    retry: false,
    enabled: !media,
  });

  /* Where the file turned out to be, when that is not where it was named — so the tab says what
   * was opened rather than what was clicked, and a second link to the same file finds this tab. */
  const found = read.data?.path;
  useEffect(() => {
    if (found && found !== file.path && found !== file.resolved) resolve(host, file.path, found);
  }, [found, file.path, file.resolved, host, resolve]);

  const error = read.error instanceof Error ? read.error.message : read.error ? String(read.error) : "";
  return (
    <FileDocument
      variant="panel"
      name={file.resolved || found || file.path}
      content={media ? null : (read.data?.content ?? null)}
      error={error}
      candidates={read.error instanceof AmbiguousPath ? read.error.candidates : undefined}
      onPick={(picked) => replace(host, file.path, picked)}
      projectId={projectId}
      onOpenOnHost={(reveal) => openWorkspaceFile(file.path, reveal, projectId)}
    />
  );
}

/* ── The folder ───────────────────────────────────────────────────────── */

function Folder({
  detail,
  activePath,
}: {
  detail: { projectId?: number | null } | undefined;
  activePath?: string;
}) {
  const projectId = detail?.projectId ?? null;
  const { data: projects } = useQuery({
    queryKey: keys.projects(),
    queryFn: fetchProjects,
    enabled: projectId != null,
  });

  if (!detail) return null;
  if (projectId == null) {
    return (
      <Empty title="No project selected">
        This chat isn't in a project. Pick one from the menu above the chat and its files show up here.
        Files he mentions still open here.
      </Empty>
    );
  }
  if (!projects) return null;
  const project = projects.find((one) => one.id === projectId);
  const directory = project?.directory?.trim() ?? "";
  if (!project || !directory) {
    return (
      <Empty title={project ? `${project.name} has no folder` : "No project folder"}>
        What he writes for it lands in his own folder. Give the project a folder and its files show up
        here.
      </Empty>
    );
  }
  return <Tree key={directory} name={project.name} root={directory.replace(/\/+$/, "")} activePath={activePath} />;
}

function Tree({ name, root, activePath }: { name: string; root: string; activePath?: string }) {
  const cache = useQueryClient();
  const [open, setOpen] = useState<Set<string>>(() => OPEN.get(root) ?? new Set());
  const [showHidden, setShowHidden] = useState(readHidden);
  const [refused, setRefused] = useState("");
  const top = useFolder(root, true);

  useEffect(() => {
    OPEN.set(root, open);
  }, [root, open]);

  const toggle = (path: string) =>
    setOpen((was) => {
      const next = new Set(was);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const hidden = (value: boolean) => {
    setShowHidden(value);
    try {
      localStorage.setItem(HIDDEN_KEY, String(value));
    } catch {
      /* the choice holds for this visit, which is all a failed write can cost */
    }
  };

  /** A hand-off to this machine, whose failure is said under the header rather than lost. */
  const reveal = (path: string) =>
    openOnHost(path, true).catch((error: unknown) =>
      setRefused(error instanceof Error ? error.message : "couldn't show that in Finder"),
    );

  return (
    <section aria-label={`Files in ${name}`} className="flex h-full min-h-0 flex-col">
      <div className="border-border flex h-8 shrink-0 items-center gap-2 border-b ps-3.5 pe-1.5">
        <div className="flex min-w-0 flex-1 items-baseline gap-2" title={root}>
          <span className="text-foreground shrink-0 truncate text-ui-sm font-medium">{name}</span>
          <span className="text-muted-foreground/80 min-w-0 truncate font-mono text-ui-xs">{homeShort(root)}</span>
        </div>
        {/* His file tools announce what they write; a shell command he runs, or anything done in
            Finder, does not — so without this those would only show on the next change he makes. */}
        <IconButton label="Re-read the folder" onClick={() => void cache.invalidateQueries({ queryKey: ["workspace"] })}>
          <RefreshCw className={cn(top.isFetching && "animate-spin")} />
        </IconButton>
        <IconButton label="Show the folder in Finder" onClick={() => void reveal(root)}>
          <FolderOpen />
        </IconButton>
      </div>

      {refused ? (
        <p role="alert" className="text-destructive px-3.5 pt-2 text-ui-sm">
          {refused}
        </p>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto px-1.5 py-1.5">
        {top.error ? (
          <div role="alert" className="px-2 py-2 text-ui">
            <p className="text-destructive">
              {top.error instanceof Error ? top.error.message : "Couldn't read the folder."}
            </p>
            <button
              type="button"
              onClick={() => void top.refetch()}
              className="text-muted-foreground hover:text-foreground mt-1.5 underline-offset-2 hover:underline"
            >
              Try again
            </button>
          </div>
        ) : (
          <Level
            dir={root}
            depth={0}
            entries={top.data}
            open={open}
            onToggle={toggle}
            showHidden={showHidden}
            onReveal={reveal}
            activePath={activePath}
          />
        )}
      </div>

      <div className="border-border flex h-8 shrink-0 items-center border-t px-3.5">
        <button
          type="button"
          role="switch"
          aria-checked={showHidden}
          onClick={() => hidden(!showHidden)}
          className="text-muted-foreground hover:text-foreground flex items-center gap-2 text-ui-sm transition-colors"
        >
          <span
            aria-hidden
            className={cn(
              "border-input relative h-3 w-[22px] shrink-0 rounded-full border transition-colors",
              showHidden ? "bg-foreground/25" : "bg-muted",
            )}
          >
            <span
              className={cn(
                "absolute top-px left-px size-2 rounded-full transition-transform",
                showHidden ? "bg-foreground translate-x-[10px]" : "bg-muted-foreground/80",
              )}
            />
          </span>
          <span>
            Show hidden <span className="text-muted-foreground/60 font-mono">.kith .git</span>
          </span>
        </button>
      </div>
    </section>
  );
}

type LevelProps = {
  open: Set<string>;
  onToggle: (path: string) => void;
  showHidden: boolean;
  onReveal: (path: string) => void;
  /** The file in front in the strip, which its row says. */
  activePath?: string;
};

/** One folder's contents: its folders first, then its files, each by name. */
function Level({
  dir,
  depth,
  entries,
  ...tree
}: LevelProps & { dir: string; depth: number; entries: WorkspaceEntry[] | undefined }) {
  if (!entries) {
    return (
      <p className="text-muted-foreground/80 py-1 text-ui" style={{ paddingLeft: 8 + depth * 14 }}>
        Looking…
      </p>
    );
  }
  const shown = visibleEntries(sortEntries(entries, "name"), { showHidden: tree.showHidden, filter: "" });
  if (!shown.length) {
    return (
      <p className="text-muted-foreground/70 py-1 text-ui-sm" style={{ paddingLeft: 8 + depth * 14 }}>
        {depth === 0 ? "The folder is empty." : "Empty"}
      </p>
    );
  }
  return (
    <ul aria-label={depth === 0 ? "Project files" : undefined}>
      {shown.map((entry) => (
        <Row key={entry.name} entry={entry} path={joinPath(dir, entry.name)} depth={depth} {...tree} />
      ))}
    </ul>
  );
}

function Row({ entry, path, depth, ...tree }: LevelProps & { entry: WorkspaceEntry; path: string; depth: number }) {
  const isDir = entry.type === "dir";
  const expanded = isDir && tree.open.has(path);
  const openFile = useOpenFile();
  // In a chat's column the file in front of the strip; anywhere else, the dialog's.
  const inDialog = useFileViewer((state) => state.path === path);
  const viewing = !isDir && (tree.activePath ? tree.activePath === path : inDialog);
  const children = useFolder(path, expanded);
  const act = () => (isDir ? tree.onToggle(path) : openFile(path));

  return (
    <li>
      <ContextMenu>
        <ContextMenuTrigger asChild>
          <button
            type="button"
            onClick={act}
            aria-expanded={isDir ? expanded : undefined}
            aria-current={viewing || undefined}
            title={entry.modified ? `${entry.name} — changed ${modifiedLabel(entry.modified)}` : entry.name}
            className={cn(
              "flex h-[26px] w-full min-w-0 items-center gap-1.5 rounded-md pr-2 text-left text-ui transition-colors",
              "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none focus-visible:ring-inset",
              viewing ? "bg-accent text-foreground" : "text-foreground/85 hover:bg-accent/50",
              "data-[state=open]:bg-accent/60",
            )}
            style={{ paddingLeft: 4 + depth * 14 }}
          >
            <ChevronRight
              aria-hidden
              strokeWidth={2.4}
              className={cn(
                "text-muted-foreground/50 size-[11px] shrink-0 transition-transform",
                expanded && "rotate-90",
                !isDir && "invisible",
              )}
            />
            <span className="text-muted-foreground/80 flex shrink-0 [&_svg]:size-3.5" aria-hidden>
              {isDir && expanded ? <FolderOpen /> : <EntryIcon entry={entry} />}
            </span>
            <span className="min-w-0 flex-1 truncate">{entry.name}</span>
            {!isDir ? (
              <span className="text-muted-foreground/60 shrink-0 text-ui-xs tabular-nums">{formatSize(entry.size)}</span>
            ) : null}
          </button>
        </ContextMenuTrigger>
        <ContextMenuContent className="w-56">
          <ContextMenuLabel className="font-mono">{entry.name}</ContextMenuLabel>
          <ContextMenuItem icon={<FolderTree className="size-3.5" />} onSelect={act}>
            {isDir ? (expanded ? "Collapse" : "Expand") : "Open"}
          </ContextMenuItem>
          <ContextMenuItem icon={<FolderOpen className="size-3.5" />} onSelect={() => tree.onReveal(path)}>
            Show in Finder
          </ContextMenuItem>
          <ContextMenuSeparator />
          <ContextMenuItem icon={<Copy className="size-3.5" />} onSelect={() => void copyText(path)}>
            Copy path
          </ContextMenuItem>
        </ContextMenuContent>
      </ContextMenu>
      {expanded ? (
        children.error ? (
          <p className="text-destructive py-1 text-ui-sm" style={{ paddingLeft: 22 + depth * 14 }}>
            {children.error instanceof Error ? children.error.message : "Couldn't read this folder."}
          </p>
        ) : (
          <Level dir={path} depth={depth + 1} entries={children.data} {...tree} />
        )
      ) : null}
    </li>
  );
}

function Empty({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center px-8 text-center">
      <FolderX className="text-muted-foreground/50 mb-3 size-6" aria-hidden />
      <p className="text-foreground/90 text-ui font-medium">{title}</p>
      <p className="text-muted-foreground mt-1.5 max-w-[280px] text-ui-sm leading-relaxed">{children}</p>
    </div>
  );
}
