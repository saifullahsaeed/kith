/** The Files screen's arithmetic, kept apart from the components so it can be tested without
 *  rendering anything. */

export type SortBy = "name" | "size" | "modified";

/** Folders first, then the chosen column. Size and date descend — "biggest" and "most recent"
 *  are what those questions mean. */
export function sortEntries<T extends { name: string; type: string; size: number; modified?: number }>(
  entries: readonly T[],
  sortBy: SortBy,
): T[] {
  return [...entries].sort((a, b) => {
    if (a.type !== b.type) return a.type === "dir" ? -1 : 1;
    if (sortBy === "size") return b.size - a.size || a.name.localeCompare(b.name);
    if (sortBy === "modified") return (b.modified ?? 0) - (a.modified ?? 0) || a.name.localeCompare(b.name);
    return a.name.localeCompare(b.name);
  });
}

/** What the folder shows: dot-files only when asked for, and only names containing the filter. */
export function visibleEntries<T extends { name: string }>(
  entries: readonly T[],
  { showHidden, filter }: { showHidden: boolean; filter: string },
): T[] {
  const want = filter.trim().toLowerCase();
  return entries.filter(
    (entry) =>
      (showHidden || !entry.name.startsWith(".")) && (!want || entry.name.toLowerCase().includes(want)),
  );
}

/** Every folder above `path` and `path` itself, outermost first: `a/b/c` → `a`, `a/b`, `a/b/c`. */
export function ancestorsOf(path: string): string[] {
  if (!path || path === ".") return [];
  const parts = path.split("/").filter(Boolean);
  return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
}

/** `a/b` + `c` → `a/b/c`, with the root spelled `.` as the listing API spells it. */
export function joinPath(dir: string, name: string): string {
  return dir === "." || !dir ? name : `${dir}/${name}`;
}

/** The folder above, or `.` at the top. */
export function parentOf(path: string): string {
  const parts = path.split("/").filter(Boolean);
  return parts.length > 1 ? parts.slice(0, -1).join("/") : ".";
}

/** "Today, 10:36 AM", "Yesterday, 6:32 PM", "Mon, 9:41 AM", then "12 Jun" — the file list's
 *  modified column, which wants the time while it is recent and only the date after a week. */
export function modifiedLabel(epochSeconds: number, now = new Date()): string {
  if (!epochSeconds) return "";
  const at = new Date(epochSeconds * 1000);
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(at)) / 86_400_000);
  const clock = at.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (days <= 0) return `Today, ${clock}`;
  if (days === 1) return `Yesterday, ${clock}`;
  if (days < 7) return `${at.toLocaleDateString(undefined, { weekday: "short" })}, ${clock}`;
  if (at.getFullYear() === now.getFullYear())
    return at.toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return at.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** Lines as an editor counts them: a trailing newline ends the last line, it does not start one. */
export function lineTotal(text: string): number {
  if (!text) return 0;
  const n = text.split("\n").length;
  return text.endsWith("\n") ? n - 1 : n;
}

/** An absolute path the way the screen prints it: the home folder as `~`. */
export function homeShort(path: string): string {
  return path.replace(/^\/Users\/[^/]+/, "~").replace(/^\/home\/[^/]+/, "~");
}
