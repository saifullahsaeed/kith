/**
 * What he changes on a canvas by hand: how it is saved, and the edits the menus make.
 *
 * Every edit is a list of ops the server applies to the index as it is now (`PATCH`), so one made
 * while Kith is adding artboards keeps both. The edits themselves are pure functions here, and
 * the menus only choose between them.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef } from "react";

import { pageOfItem, patchCanvas, type CanvasData, type CanvasIndex, type CanvasOp } from "@/lib/canvas/api";
import { readingOrder } from "@/lib/canvas/rows";
import { keys } from "@/lib/query-keys";

/** Saves edits, written once; the canvas comes back as the server now holds it. */
export function useCanvasEdits(slug: string | null, version: string): (ops: CanvasOp[]) => Promise<void> {
  const client = useQueryClient();
  const latest = useRef(version);
  latest.current = version;
  return useCallback(
    async (ops: CanvasOp[]) => {
      if (!slug || !ops.length) return;
      try {
        const saved = await patchCanvas(slug, latest.current, ops);
        client.setQueryData<CanvasData>(keys.canvas(slug), (old) => (old ? { ...old, index: saved.index, version: saved.version } : old));
      } catch {
        void client.invalidateQueries({ queryKey: keys.canvas(slug) });
      }
    },
    [slug, client],
  );
}

/** The first of `<letter>1`, `<letter>2`, … past the count that nothing has, as the server mints. */
function mint(letter: string, taken: readonly string[], from = taken.length + 1): string {
  let n = from;
  while (taken.includes(`${letter}${n}`)) n += 1;
  return `${letter}${n}`;
}

/** Screens in the order they read, whichever he clicked first. */
function inOrder(index: CanvasIndex, files: readonly string[]): string[] {
  const pages = index.pages.length ? index.pages.map((page) => page.id) : [null];
  return pages.flatMap((page) => readingOrder(index, page)).filter((file) => files.includes(file));
}

export function toPage(index: CanvasIndex, files: readonly string[], page: string): CanvasOp[] {
  return [{ op: "arrange", artboards: inOrder(index, files).map((file) => ({ file, page, place: "end" as const })) }];
}

export function toRow(index: CanvasIndex, files: readonly string[], row: string): CanvasOp[] {
  return [{ op: "arrange", artboards: inOrder(index, files).map((file) => ({ file, row })) }];
}

/** A new page: its op and its id. A canvas with no pages has one already, which becomes `p1`. */
export function newPage(index: CanvasIndex, name: string): { ops: CanvasOp[]; id: string } {
  const ids = index.pages.map((page) => page.id);
  const id = mint("p", ids, Math.max(2, ids.length + 1));
  return { id, ops: [{ op: "pages", do: "add", page: { id, name } }] };
}

/** A new row at the end of a page: its op and its title's id. */
export function newRow(index: CanvasIndex, page: string | null, text: string): { ops: CanvasOp[]; id: string } {
  const id = mint("n", Object.keys(index.notes));
  return { id, ops: [{ op: "notes", notes: [{ id, text, kind: "title1", ...(page ? { page } : {}) }] }] };
}

/** Whether a page holds nothing, which is when it can be removed. */
export function isEmpty(index: CanvasIndex, page: string): boolean {
  const on = (item: { page?: string }) => pageOfItem(index, item) === page;
  return !Object.values(index.boards).some(on) && !Object.values(index.notes).some(on);
}
