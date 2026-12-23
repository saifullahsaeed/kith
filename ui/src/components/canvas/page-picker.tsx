/**
 * Which page of the canvas this is, and the way to another.
 *
 * One control, the same shape as the canvas's title beside it: closed it is the page's name,
 * open it lists every page with how many screens it holds. It was a strip of tabs, which a
 * canvas outgrows by its fourth round: the names are sentences ("Round 3 — the working week,
 * app by app"), so the strip scrolled sideways under the toolbar and the page in front could be
 * off the end of it. A list has room for any number of them, each named in full.
 *
 * Renaming, adding and removing a page are here too, under the pages, and act on the page in
 * front. A temporary view has nowhere to keep a change, so it gets the list alone.
 */
import { Check, ChevronDown } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { useMemo } from "react";

import { usePrompt } from "@/components/ui/prompt";
import { pageOfItem, type CanvasIndex, type CanvasOp } from "@/lib/canvas/api";
import { isEmpty, newPage } from "@/lib/canvas/edits";
import { cn } from "@/lib/utils";

const ITEM = cn(
  "flex h-7 cursor-default items-center gap-2 rounded-md px-2 text-ui outline-none select-none",
  "data-[highlighted]:bg-accent data-[highlighted]:text-accent-foreground",
  "data-[disabled]:pointer-events-none data-[disabled]:opacity-40",
);
/** An action under the pages, stepped in by the tick's width so it lines up with their names. */
const ACTION = cn(ITEM, "ps-[30px]");

export function PagePicker({
  index,
  page,
  commit,
  onOpen,
}: {
  index: CanvasIndex;
  /** The page in front. */
  page: string | null;
  /** Null on a temporary view, which has nowhere to keep a change. */
  commit: ((ops: CanvasOp[]) => Promise<void>) | null;
  /** Puts a page in front: one chosen, or one just added. */
  onOpen: (id: string) => void;
}) {
  const prompt = usePrompt();
  const front = index.pages.find((one) => one.id === page) ?? index.pages[0];
  const screens = useMemo(() => {
    const count = new Map<string, number>();
    for (const board of Object.values(index.boards)) {
      const on = pageOfItem(index, board);
      if (on) count.set(on, (count.get(on) ?? 0) + 1);
    }
    return count;
  }, [index]);
  if (!front) return null;

  const rename = async () => {
    if (!commit) return;
    const name = await prompt({ title: "Rename the page", initial: front.name });
    if (name) await commit([{ op: "pages", do: "rename", page: { id: front.id, name } }]);
  };
  const add = async () => {
    if (!commit) return;
    const name = await prompt({ title: "New page", placeholder: `Round ${index.pages.length + 1}`, confirmLabel: "Add" });
    if (!name) return;
    const made = newPage(index, name);
    await commit(made.ops);
    onOpen(made.id);
  };

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label={`Page: ${front.name}`}
          title={front.name}
          className={cn(
            "text-muted-foreground text-ui-sm flex h-7 min-w-0 shrink cursor-pointer items-center gap-1 rounded-md px-2 transition-colors outline-none",
            "hover:bg-accent hover:text-foreground focus-visible:bg-accent data-[state=open]:bg-accent data-[state=open]:text-foreground",
          )}
        >
          <span className="truncate">{front.name}</span>
          <ChevronDown className="size-3 shrink-0 opacity-60" aria-hidden />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          sideOffset={4}
          collisionPadding={8}
          className={cn(
            "animate-in fade-in-0 zoom-in-95 border-border bg-popover text-popover-foreground z-50 rounded-lg border p-1 shadow-lg duration-100",
            "max-h-(--radix-dropdown-menu-content-available-height) max-w-[min(26rem,calc(100vw-1rem))] min-w-56 overflow-y-auto",
          )}
        >
          <DropdownMenu.RadioGroup value={front.id} onValueChange={onOpen}>
            {index.pages.map((one) => (
              <DropdownMenu.RadioItem key={one.id} value={one.id} className={ITEM}>
                <Check
                  className={cn("size-3.5 shrink-0", one.id === front.id ? "text-kith" : "opacity-0")}
                  aria-hidden
                />
                <span className="min-w-0 flex-1 truncate">{one.name}</span>
                <span
                  className="text-muted-foreground/70 text-ui-xs shrink-0 ps-3 tabular-nums"
                  title={`${screens.get(one.id) ?? 0} screens`}
                  aria-hidden
                >
                  {screens.get(one.id) ?? 0}
                </span>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
          {commit ? (
            <>
              <DropdownMenu.Separator className="bg-border/60 -mx-1 my-1 h-px" />
              <DropdownMenu.Item className={ACTION} onSelect={() => void add()}>
                New page…
              </DropdownMenu.Item>
              <DropdownMenu.Item className={ACTION} onSelect={() => void rename()}>
                Rename this page…
              </DropdownMenu.Item>
              <DropdownMenu.Item
                className={ACTION}
                disabled={!isEmpty(index, front.id)}
                onSelect={() => void commit([{ op: "pages", do: "remove", page: { id: front.id } }])}
              >
                Remove this page
              </DropdownMenu.Item>
            </>
          ) : null}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
