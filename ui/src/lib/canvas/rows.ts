/**
 * A canvas as a list: its pages, the rows on each, and the screens in each row, in the order
 * they read on the board. It is what the Screens list shows, what Play steps through, and what
 * finding a screen by name searches.
 *
 * A row is the server's (`canvas_layout._row_members`): a `title1` note heads everything on its
 * page from its own top down to the next title's. Screens above the first title, or on a page with
 * no titles, are a row with no name. Within a row, left to right.
 *
 * Pure: no React, no DOM.
 */
import { pageOfItem, type CanvasIndex, type CanvasPage } from "./api";

export interface Row {
  /** The title note's id; null for screens no title heads. */
  id: string | null;
  title: string;
  files: string[];
}

export interface PageRows {
  /** Null on a canvas with no pages of its own. */
  id: string | null;
  name: string;
  rows: Row[];
}

/** A screen's name on the canvas: its title, else its file without the ending. */
export function nameOf(index: CanvasIndex, file: string): string {
  return index.boards[file]?.title || stem(file);
}

export function stem(file: string): string {
  const name = file.split("/").pop() ?? file;
  return name.replace(/\.dc\.html$/i, "").replace(/\.html?$/i, "");
}

export function rowsOf(index: CanvasIndex, page: string | null): Row[] {
  const titles = Object.entries(index.notes)
    .filter(([, note]) => note.kind === "title1" && pageOfItem(index, note) === page)
    .sort(([, a], [, b]) => a.y - b.y);
  const loose: Row = { id: null, title: "", files: [] };
  const rows = titles.map(([id, note]): Row => ({ id, title: note.text, files: [] }));
  const files = Object.keys(index.boards).filter((file) => pageOfItem(index, index.boards[file]) === page);
  for (const file of files) {
    const { y } = index.boards[file];
    let at = -1;
    while (at + 1 < titles.length && titles[at + 1][1].y <= y) at += 1;
    (at < 0 ? loose : rows[at]).files.push(file);
  }
  const all = loose.files.length ? [loose, ...rows] : rows;
  for (const row of all) {
    row.files.sort((a, b) => index.boards[a].x - index.boards[b].x || index.boards[a].y - index.boards[b].y);
  }
  return all;
}

export function outline(index: CanvasIndex): PageRows[] {
  const pages: (CanvasPage | null)[] = index.pages.length ? index.pages : [null];
  return pages.map((page) => ({ id: page?.id ?? null, name: page?.name ?? "", rows: rowsOf(index, page?.id ?? null) }));
}

/** A page's screens as they read: row by row, left to right. */
export function readingOrder(index: CanvasIndex, page: string | null): string[] {
  return rowsOf(index, page).flatMap((row) => row.files);
}

/**
 * Where Play starts: the first of the screens he selected, or with none selected the one the canvas
 * says it opens on, else the page's first. Null when none of them plays.
 */
export function startOf(index: CanvasIndex, page: string | null, selected: readonly string[] = []): string | null {
  const plays = (file: string) => !!index.boards[file]?.is_interactive;
  if (selected.length) return readingOrder(index, page).find((file) => selected.includes(file) && plays(file)) ?? null;
  const { launch } = index;
  if (launch?.view === "focused" && index.boards[launch.file]) return launch.file;
  return readingOrder(index, page).find(plays) ?? null;
}

export const plain = (text: string) => text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();

/**
 * The outline with only the screens that hold every word of `query`, in their name, file, row or
 * page, and those that say it (`said`, from the server). Rows and pages with none left are dropped.
 */
export function search(
  pages: readonly PageRows[],
  index: CanvasIndex,
  query: string,
  said: Readonly<Record<string, string>> = {},
): PageRows[] {
  const words = plain(query).split(/\s+/).filter(Boolean);
  if (!words.length) return [...pages];
  return pages
    .map((page) => ({
      ...page,
      rows: page.rows
        .map((row) => ({
          ...row,
          files: row.files.filter((file) => {
            if (said[file]) return true;
            const called = plain(`${nameOf(index, file)} ${file} ${row.title} ${page.name}`);
            return words.every((word) => called.includes(word));
          }),
        }))
        .filter((row) => row.files.length),
    }))
    .filter((page) => page.rows.length);
}
