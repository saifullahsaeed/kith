/**
 * The canvas as a list: every page, row and screen, and a way to find one by its name
 * or by what it says.
 *
 * A board of two hundred phones is legible only zoomed in, and by then you are looking at four of
 * them. This is how he gets from "the rejected invoice" to that screen, from the board or from
 * Play, on whichever page it is. The page in front is open; the others open when he asks, or when
 * a search finds something on them.
 *
 * Under the list is the one question the board cannot answer about the selected screen: where it
 * goes and what leads to it, other pages included. With nothing selected the same place says what
 * is wrong with the links, and is not there when nothing is.
 */
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { IconButton } from "@/components/ui/icon-button";
import { fetchSaid, type CanvasIndex, type CanvasLinks } from "@/lib/canvas/api";
import { nameOf, outline, plain, search } from "@/lib/canvas/rows";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/** What is wrong is said in full up to here; a longer list is a flow nobody has linked yet. */
const PROBLEMS = 12;

/** He has stopped typing. */
const PAUSE = 150;

/**
 * The screens that say what he typed. Until the answer to the next letter is in, those of the last
 * answer whose line still has it: never a screen that only said something he has typed over.
 */
function useSaid(slug: string | null, query: string): Record<string, string> {
  const typed = query.trim();
  const [asked, setAsked] = useState("");
  useEffect(() => {
    const wait = setTimeout(() => setAsked(typed), typed ? PAUSE : 0);
    return () => clearTimeout(wait);
  }, [typed]);
  const { data, isPlaceholderData } = useQuery({
    queryKey: keys.canvasSaid(slug ?? "", asked),
    queryFn: () => fetchSaid(slug ?? "", asked),
    // One letter is on every screen.
    enabled: !!slug && asked.length > 1,
    placeholderData: (previous) => previous,
  });
  return useMemo(() => {
    if (!data || typed.length < 2) return NONE;
    if (asked === typed && !isPlaceholderData) return data;
    const wanted = plain(typed).replace(/\s+/g, " ");
    return Object.fromEntries(Object.entries(data).filter(([, line]) => plain(line).includes(wanted)));
  }, [data, isPlaceholderData, asked, typed]);
}
const NONE: Record<string, string> = {};

export interface ScreensListProps {
  /** Null on a temporary view, where only names are searched. */
  slug: string | null;
  index: CanvasIndex;
  /** The page in front. */
  page: string | null;
  /** The one screen selected, or being played. */
  current: string | null;
  selected: readonly string[];
  links: CanvasLinks | undefined;
  onGo: (file: string, at?: string) => void;
  onClose: () => void;
}

export function ScreensList({ slug, index, page, current, selected, links, onGo, onClose }: ScreensListProps) {
  const [query, setQuery] = useState("");
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const all = useMemo(() => outline(index), [index]);
  const said = useSaid(slug, query);
  const found = useMemo(() => search(all, index, query, said), [all, index, query, said]);
  const searching = query.trim() !== "";
  const shown = useRef<HTMLButtonElement | null>(null);

  // The screen he is on, wherever he got there from, is in sight in the list.
  useEffect(() => {
    shown.current?.scrollIntoView?.({ block: "nearest" });
  }, [current]);

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      const first = found[0]?.rows[0]?.files[0];
      if (first && searching) onGo(first);
    } else if (event.key === "Escape" && query) {
      event.preventDefault();
      event.stopPropagation();
      setQuery("");
    }
  };

  return (
    <aside
      aria-label="Screens"
      data-screens
      className="border-border bg-background flex w-60 shrink-0 flex-col border-e @max-[40rem]:absolute @max-[40rem]:inset-y-0 @max-[40rem]:left-0 @max-[40rem]:z-30 @max-[40rem]:shadow-lg"
    >
      <div className="flex shrink-0 items-center gap-1 p-2">
        <input
          type="search"
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Find a screen"
          aria-label="Find a screen"
          className="bg-muted focus:ring-ring/40 text-ui-sm h-7 min-w-0 flex-1 rounded-md px-2 outline-none focus:ring-1 [&::-webkit-search-cancel-button]:hidden"
        />
        <IconButton label="Close the list" size="xs" onClick={onClose}>
          <X />
        </IconButton>
      </div>
      <div role="listbox" aria-label="Screens" className="min-h-0 flex-1 overflow-y-auto px-1 pb-2">
        {found.map((one) => {
          const id = one.id ?? "";
          const open = searching || (opened[id] ?? one.id === page);
          const count = one.rows.reduce((sum, row) => sum + row.files.length, 0);
          return (
            <div key={id} role="group" aria-label={one.name || undefined}>
              {all.length > 1 ? (
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => setOpened((was) => ({ ...was, [id]: !open }))}
                  className="text-foreground text-ui-sm hover:bg-accent flex h-7 w-full cursor-pointer items-center gap-1 rounded-md px-1 font-medium"
                >
                  <ChevronRight className={cn("text-muted-foreground size-3.5 shrink-0 transition-transform", open && "rotate-90")} />
                  <span className="min-w-0 flex-1 truncate text-start">{one.name}</span>
                  <span className="text-muted-foreground text-ui-xs shrink-0 pe-1 font-normal tabular-nums">{count}</span>
                </button>
              ) : null}
              {open
                ? one.rows.map((row) => (
                    <div key={row.id ?? "loose"} role="presentation">
                      {row.title ? (
                        <div className="text-muted-foreground text-ui-xs truncate px-2 pt-2 pb-0.5" title={row.title}>
                          {row.title}
                        </div>
                      ) : null}
                      {row.files.map((file) => (
                        <button
                          key={file}
                          ref={file === current ? shown : undefined}
                          type="button"
                          role="option"
                          aria-selected={selected.includes(file) || file === current}
                          title={file}
                          onClick={() => onGo(file)}
                          className={cn(
                            "text-ui-sm block min-h-6.5 w-full cursor-pointer truncate rounded-md px-2 text-start transition-colors",
                            selected.includes(file) || file === current
                              ? "bg-accent text-foreground"
                              : "text-foreground/80 hover:bg-accent hover:text-foreground",
                          )}
                        >
                          {nameOf(index, file)}
                          {said[file] ? <span className="text-muted-foreground text-ui-xs block truncate pb-1">{said[file]}</span> : null}
                        </button>
                      ))}
                    </div>
                  ))
                : null}
            </div>
          );
        })}
        {found.length ? null : <div className="text-muted-foreground text-ui-sm px-2 py-3">No screen is called that or says it.</div>}
      </div>
      {links ? (
        current && index.boards[current] ? (
          <Leads index={index} file={current} links={links} onGo={onGo} />
        ) : (
          <Problems index={index} links={links} onGo={onGo} />
        )
      ) : null}
    </aside>
  );
}

function Foot({ children }: { children: ReactNode }) {
  return <div className="border-border max-h-[45%] shrink-0 overflow-y-auto border-t px-1 py-2">{children}</div>;
}

function Group({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label} className="pb-1">
      <div className="text-muted-foreground text-ui-xs px-2 pb-0.5">{label}</div>
      {children}
    </div>
  );
}

function Line({ onClick, title, children }: { onClick?: () => void; title?: string; children: ReactNode }) {
  const shape = "text-ui-sm flex min-h-6.5 w-full items-center gap-1 rounded-md px-2 text-start";
  if (!onClick) {
    return (
      <div className={cn(shape, "text-destructive")} title={title}>
        {children}
      </div>
    );
  }
  return (
    <button type="button" title={title} onClick={onClick} className={cn(shape, "hover:bg-accent cursor-pointer")}>
      {children}
    </button>
  );
}

/** Where one screen goes, and what leads to it. */
function Leads({ index, file, links, onGo }: { index: CanvasIndex; file: string; links: CanvasLinks; onGo: ScreensListProps["onGo"] }) {
  const out = links.links[file] ?? [];
  const back = Object.keys(links.links).filter((one) => one !== file && index.boards[one] && links.links[one].some((link) => link.to === file));
  if (!out.length && !back.length) return null;
  return (
    <Foot>
      {out.length ? (
        <Group label="Goes to">
          {out.map((link) =>
            index.boards[link.to] ? (
              <Line key={link.to + (link.at ?? "")} title={link.to + (link.at ?? "")} onClick={() => onGo(link.to, link.at)}>
                <span className="max-w-[75%] shrink-0 truncate">{nameOf(index, link.to)}</span>
                <span className="text-muted-foreground min-w-0 truncate">{link.label}</span>
              </Line>
            ) : (
              <Line key={link.to + (link.at ?? "")} title="Play can't follow this link">
                <span className="min-w-0 truncate">
                  {link.label ? `${link.label} → ` : ""}
                  {link.to} isn't on this canvas
                </span>
              </Line>
            ),
          )}
        </Group>
      ) : null}
      {back.length ? (
        <Group label="Reached from">
          {back.map((one) => (
            <Line key={one} title={one} onClick={() => onGo(one)}>
              <span className="min-w-0 truncate">{nameOf(index, one)}</span>
            </Line>
          ))}
        </Group>
      ) : null}
    </Foot>
  );
}

/** What is wrong with the links, when something is. */
function Problems({ index, links, onGo }: { index: CanvasIndex; links: CanvasLinks; onGo: ScreensListProps["onGo"] }) {
  const { broken = [], no_way_in = [], no_way_out = [] } = links.flow;
  const lines = [
    ...broken.map(({ file, to }) => ({ key: `b${file}${to}`, file, said: `goes to ${to}, not on this canvas` })),
    ...no_way_in.map((file) => ({ key: `i${file}`, file, said: "nothing leads here" })),
    ...no_way_out.map((file) => ({ key: `o${file}`, file, said: "leads nowhere" })),
  ];
  if (!lines.length) return null;
  return (
    <Foot>
      <Group label="Links to fix">
        {lines.slice(0, PROBLEMS).map(({ key, file, said }) => (
          <Line key={key} title={`${file}: ${said}`} onClick={() => onGo(file)}>
            <span className="max-w-[50%] shrink-0 truncate">{nameOf(index, file)}</span>
            <span className="text-muted-foreground min-w-0 truncate">{said}</span>
          </Line>
        ))}
        {lines.length > PROBLEMS ? <div className="text-muted-foreground text-ui-xs px-2 pt-1">and {lines.length - PROBLEMS} more</div> : null}
      </Group>
    </Foot>
  );
}
