/**
 * The board's right-click menus: on a screen (or the selected ones), on a row's title, and on
 * empty board. Each is what can be done to the thing under the pointer, so the board's chrome
 * holds no button for any of it.
 */
import { usePrompt } from "@/components/ui/prompt";
import {
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuLabel,
  ContextMenuSeparator,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
} from "@/components/ui/context-menu";
import type { CanvasIndex, CanvasOp } from "@/lib/canvas/api";
import { newPage, newRow, toPage, toRow } from "@/lib/canvas/edits";
import type { Point } from "@/lib/canvas/geometry";
import { nameOf, rowsOf } from "@/lib/canvas/rows";
import { useCanvas } from "@/lib/canvas/store";

/** What was right-clicked. */
export type MenuOn = { kind: "screens"; files: string[] } | { kind: "row"; id: string } | { kind: "board"; at: Point };

export interface CanvasMenuProps {
  host: string;
  index: CanvasIndex;
  page: string | null;
  on: MenuOn;
  /** A saved canvas: a temporary view has nowhere to keep a change. */
  editable: boolean;
  commit: (ops: CanvasOp[]) => Promise<void>;
  onSticky: (at: Point) => void;
  onFit: () => void;
}

export function CanvasMenu({ host, index, page, on, editable, commit, onSticky, onFit }: CanvasMenuProps) {
  const prompt = usePrompt();
  const others = index.pages.filter((one) => one.id !== page);
  const rows = rowsOf(index, page);

  const makePage = async (then: (id: string) => CanvasOp[]) => {
    const name = await prompt({ title: "New page", placeholder: "Round 2", confirmLabel: "Add" });
    if (!name) return;
    const made = newPage(index, name);
    const moved = then(made.id);
    await commit([...made.ops, ...moved]);
    // An empty page is one to work on; screens sent to a new one leave him where he was.
    if (!moved.length) useCanvas.getState().setPage(host, made.id);
  };
  const makeRow = async (then: (id: string) => CanvasOp[]) => {
    const name = await prompt({ title: "New row", placeholder: "What these screens are", confirmLabel: "Add" });
    if (!name) return;
    const made = newRow(index, page, name);
    await commit([...made.ops, ...then(made.id)]);
  };

  if (on.kind === "screens") {
    const { files } = on;
    const one = files.length === 1 ? files[0] : null;
    const open = (mode: "play" | "focus") => one && useCanvas.getState().setMode(host, mode, one);
    const rename = async () => {
      if (!one) return;
      const title = await prompt({ title: "Rename the screen", initial: nameOf(index, one) });
      if (title) await commit([{ op: "arrange", artboards: [{ file: one, title }] }]);
    };
    // Where it already is, is not somewhere to move it.
    const elsewhere = rows.filter((row) => row.id && !files.every((file) => row.files.includes(file)));
    return (
      <ContextMenuContent>
        {one ? (
          <>
            <ContextMenuItem onSelect={() => open("play")}>Play from here</ContextMenuItem>
            <ContextMenuItem onSelect={() => open("focus")}>Look closer</ContextMenuItem>
          </>
        ) : (
          <ContextMenuLabel>{files.length} screens</ContextMenuLabel>
        )}
        {editable ? (
          <>
            <ContextMenuSeparator />
            {one ? <ContextMenuItem onSelect={() => void rename()}>Rename…</ContextMenuItem> : null}
            <ContextMenuSub>
              <ContextMenuSubTrigger>Move to</ContextMenuSubTrigger>
              <ContextMenuSubContent className="max-h-96 max-w-72 overflow-y-auto">
                {elsewhere.length ? <ContextMenuLabel>Rows on this page</ContextMenuLabel> : null}
                {elsewhere.map((row) => (
                  <ContextMenuItem key={row.id} onSelect={() => void commit(toRow(index, files, row.id!))}>
                    {row.title}
                  </ContextMenuItem>
                ))}
                <ContextMenuItem onSelect={() => void makeRow((id) => toRow(index, files, id))}>New row…</ContextMenuItem>
                <ContextMenuSeparator />
                {others.length ? <ContextMenuLabel>Pages</ContextMenuLabel> : null}
                {others.map((one) => (
                  <ContextMenuItem key={one.id} onSelect={() => void commit(toPage(index, files, one.id))}>
                    {one.name}
                  </ContextMenuItem>
                ))}
                <ContextMenuItem onSelect={() => void makePage((id) => toPage(index, files, id))}>New page…</ContextMenuItem>
              </ContextMenuSubContent>
            </ContextMenuSub>
          </>
        ) : null}
      </ContextMenuContent>
    );
  }

  if (on.kind === "row") {
    const { id } = on;
    const row = rows.find((one) => one.id === id);
    if (!row) return null;
    const rename = async () => {
      const text = await prompt({ title: "Rename the row", initial: row.title });
      if (text) await commit([{ op: "notes", notes: [{ id, text }] }]);
    };
    const move = (to: string): CanvasOp[] => [{ op: "notes", notes: [{ id, page: to }] }];
    return (
      <ContextMenuContent>
        <ContextMenuItem disabled={!row.files.length} onSelect={() => useCanvas.getState().select(host, row.files)}>
          Select the row
        </ContextMenuItem>
        {editable ? (
          <>
            <ContextMenuItem onSelect={() => void rename()}>Rename…</ContextMenuItem>
            <ContextMenuSub>
              <ContextMenuSubTrigger>Move the row to</ContextMenuSubTrigger>
              <ContextMenuSubContent className="max-h-96 max-w-72 overflow-y-auto">
                {others.map((one) => (
                  <ContextMenuItem key={one.id} onSelect={() => void commit(move(one.id))}>
                    {one.name}
                  </ContextMenuItem>
                ))}
                <ContextMenuItem onSelect={() => void makePage(move)}>New page…</ContextMenuItem>
              </ContextMenuSubContent>
            </ContextMenuSub>
            {row.files.length ? null : (
              <ContextMenuItem onSelect={() => void commit([{ op: "remove_note", ids: [id] }])}>Remove the title</ContextMenuItem>
            )}
          </>
        ) : null}
      </ContextMenuContent>
    );
  }

  return (
    <ContextMenuContent>
      <ContextMenuItem onSelect={onFit}>Fit the page</ContextMenuItem>
      {editable ? (
        <>
          <ContextMenuSeparator />
          <ContextMenuItem onSelect={() => onSticky(on.at)}>Sticky here</ContextMenuItem>
          <ContextMenuItem onSelect={() => void makeRow(() => [])}>New row…</ContextMenuItem>
          <ContextMenuItem onSelect={() => void makePage(() => [])}>New page…</ContextMenuItem>
        </>
      ) : null}
    </ContextMenuContent>
  );
}
