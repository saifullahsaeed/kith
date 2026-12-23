/**
 * What the selected screen leads to, and what leads to it, drawn on the board.
 *
 * Only for one selected screen: two hundred screens hold seven hundred links, and all of them at
 * once is a tangle that answers nothing. Links to another page have nowhere to be drawn; the list
 * of screens names those.
 *
 * Drawn behind the screens, so a line that passes one goes under it, and each screen it reaches
 * is ringed: which ones they are is the question, and a line alone made him trace it. With a whole
 * round in view the rings are all there is: there is no room between rows for a line and a title.
 */
import { memo, useMemo } from "react";

import type { CanvasLinks } from "@/lib/canvas/api";
import { arrow, type Box } from "@/lib/canvas/geometry";

const HEAD = "M0 0L-8 -4.5L-8 4.5Z";
/** How far outside a screen its ring is drawn. */
const RING = 3;
/** Between a row and the next one's title, in board px (`canvas_layout`: `ROW_GAP` less the title). */
const UNDER_ROW = 260;
/** The narrowest screen a line is drawn from, as it is the narrowest to carry its name. */
const LINES_FROM = 48;

export const LinkLines = memo(function LinkLines({
  file,
  boxes,
  links,
  zoom,
}: {
  file: string;
  /** The page's screens, where they are drawn now. */
  boxes: Readonly<Record<string, Box>>;
  links: CanvasLinks["links"];
  zoom: number;
}) {
  const { out, back } = useMemo(() => {
    const here = (one: string) => one !== file && !!boxes[one];
    const out = [...new Set((links[file] ?? []).map((link) => link.to))].filter(here);
    const back = Object.keys(links).filter((one) => here(one) && !out.includes(one) && links[one].some((link) => link.to === file));
    return { out, back };
  }, [file, boxes, links]);
  if (!boxes[file] || (!out.length && !back.length)) return null;

  const lines = boxes[file].w * zoom >= LINES_FROM;
  const scaled = (one: string): Box => {
    const box = boxes[one];
    return { x: box.x * zoom, y: box.y * zoom, w: box.w * zoom, h: box.h * zoom };
  };
  const line = (from: string, to: string, way: "in" | "out") => {
    const { path, end, angle } = arrow(scaled(from), scaled(to), UNDER_ROW * zoom);
    return (
      <g key={`${way}:${from}:${to}`} data-link={way} className={way === "out" ? "text-kith" : "text-muted-foreground"}>
        <path d={path} fill="none" stroke="currentColor" strokeWidth={1.5} strokeDasharray={way === "in" ? "4 4" : undefined} />
        <path d={HEAD} fill="currentColor" transform={`translate(${end.x} ${end.y}) rotate(${(angle * 180) / Math.PI})`} />
      </g>
    );
  };
  const ring = (one: string, way: "in" | "out") => {
    const { x, y, w, h } = scaled(one);
    return (
      <rect
        key={`ring:${one}`}
        data-ring={way}
        className={way === "out" ? "text-kith" : "text-muted-foreground"}
        x={x - RING}
        y={y - RING}
        width={w + RING * 2}
        height={h + RING * 2}
        rx={RING}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        strokeDasharray={way === "in" ? "4 4" : undefined}
      />
    );
  };
  return (
    <svg aria-hidden className="pointer-events-none absolute top-0 left-0 size-px overflow-visible">
      {back.map((one) => ring(one, "in"))}
      {out.map((one) => ring(one, "out"))}
      {lines ? back.map((from) => line(from, file, "in")) : null}
      {lines ? out.map((to) => line(file, to, "out")) : null}
    </svg>
  );
});
