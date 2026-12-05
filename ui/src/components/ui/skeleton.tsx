/** Loading shapes, drawn in the layout of what they stand in for.
 *
 * Same rule as the Control Panel's states (`control-panel/panel-states.tsx`): no spinner, because
 * a spinner over an empty area looks the same as an area that will never fill. Show the frame at
 * once and pulse the shape of the data. The pulse is `.kith-shimmer` in `index.css`: opacity only,
 * still under reduced motion.
 */
import type { CSSProperties } from "react";

import { cn } from "@/lib/utils";

/** One bar of placeholder text. `delay` staggers the pulse down a list. */
export function Skeleton({
  className,
  delay,
  style,
}: {
  className?: string;
  delay?: number;
  style?: CSSProperties;
}) {
  return (
    <span
      aria-hidden
      className={cn("kith-shimmer bg-muted block shrink-0 rounded-full", className)}
      style={{ ...style, ...(delay !== undefined ? { animationDelay: `${delay}s` } : null) }}
    />
  );
}

/** Label and help widths, irregular so the rows read as text rather than as a grid. */
const ROWS: [string, string][] = [
  ["34%", "62%"],
  ["26%", "48%"],
  ["40%", "56%"],
  ["30%", "66%"],
  ["22%", "44%"],
];

/** A settings section before its data arrives: a heading, then rows shaped like `SettingRow`,
 *  with a label, a help line, and the control on the right. */
export function SettingsSkeleton({ sections = 2, rows = 4 }: { sections?: number; rows?: number }) {
  return (
    <div role="status" aria-busy="true" aria-label="Loading">
      {Array.from({ length: sections }, (_, s) => (
        <section key={s} className="mt-6 first:mt-0">
          <div className="mb-2.5 flex h-5 items-center">
            <Skeleton className="h-2.5 w-28" delay={s * 0.2} />
          </div>
          <div className="border-border/60 bg-card overflow-hidden rounded-xl border">
            {Array.from({ length: rows }, (_, r) => {
              const [label, help] = ROWS[(s * rows + r) % ROWS.length];
              const delay = ((s * rows + r) % 10) * 0.12;
              return (
                <div
                  key={r}
                  className="border-border/60 flex items-center gap-5 px-4 py-3.5 first:border-t-0 [&+&]:border-t"
                >
                  <div className="flex min-w-0 flex-1 flex-col gap-2">
                    <Skeleton className="h-2.5" style={{ width: label }} delay={delay} />
                    <Skeleton className="bg-muted/60 h-2" style={{ width: help }} delay={delay} />
                  </div>
                  <Skeleton className="bg-muted/60 h-7 w-32 rounded-[10px]" delay={delay} />
                </div>
              );
            })}
          </div>
        </section>
      ))}
      <span className="sr-only">Loading</span>
    </div>
  );
}

/** A list before its data arrives: rows with a title and a line under it. For short lists
 *  inside a page, such as servers, hosts or fragments. */
export function ListSkeleton({ rows = 3, className }: { rows?: number; className?: string }) {
  return (
    <div role="status" aria-busy="true" aria-label="Loading" className={cn("flex flex-col gap-3 p-3", className)}>
      {Array.from({ length: rows }, (_, r) => {
        const [title, line] = ROWS[r % ROWS.length];
        return (
          <div key={r} className="flex flex-col gap-2">
            <Skeleton className="h-2.5" style={{ width: title }} delay={r * 0.12} />
            <Skeleton className="bg-muted/60 h-2" style={{ width: line }} delay={r * 0.12} />
          </div>
        );
      })}
      <span className="sr-only">Loading</span>
    </div>
  );
}
