/**
 * The canvas's title, which is also the way to another canvas.
 *
 * One control for one question: which canvas is this, and which others are there. Closed it is
 * the title; open it lists every canvas in his workspace, the most recently changed first.
 * Choosing one puts it in this chat's column in place of this one.
 */
import { useQuery } from "@tanstack/react-query";

import { Dropdown } from "@/components/ui/dropdown";
import { fetchCanvases } from "@/lib/canvas/api";
import { useCanvasPanel } from "@/lib/design/canvas-panel";
import { keys } from "@/lib/query-keys";

export function CanvasSwitcher({
  host,
  slug,
  title,
}: {
  host: string;
  /** The canvas shown, or null for a temporary view (in no list). */
  slug: string | null;
  title: string;
}) {
  const { data: canvases = [] } = useQuery({ queryKey: keys.canvases(), queryFn: fetchCanvases });

  return (
    <Dropdown
      variant="bare"
      ariaLabel="Switch canvas"
      className="min-w-0 max-w-64 shrink"
      triggerClassName="text-foreground h-7 gap-1 px-2 text-ui-sm font-medium"
      trigger={title}
      value={slug ?? ""}
      options={canvases.map((one) => ({ value: one.slug, label: one.title || one.slug }))}
      onChange={(next) => {
        if (next && next !== slug) useCanvasPanel.getState().show(host, { slug: next });
      }}
    />
  );
}
