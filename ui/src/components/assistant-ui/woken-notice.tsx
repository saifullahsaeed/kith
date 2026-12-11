import { useState, type FC } from "react";
import { BellRing, ChevronRight } from "lucide-react";

import { Markdown } from "@/components/files/markdown";
import { harnessSummary } from "@/lib/harness-lines";
import { cn } from "@/lib/utils";

/**
 * A wake, said in one line: what happened, with the notes under it folded away.
 *
 * The notes are where the length was. A finished job quotes its command and the last lines it
 * printed, so a wake in the thread was routinely a dashed box of fifteen lines of a log, and a
 * long conversation carried several of them, each one a screen of nothing you needed to read.
 * The line says what happened; the log is one click away for the time it matters.
 */
export const WokenNotice: FC<{ text: string; className?: string }> = ({ text, className }) => {
  const { headline, detail } = harnessSummary(text);
  const [open, setOpen] = useState(false);
  return (
    <div
      className={cn(
        "border-border text-muted-foreground rounded-xl border border-dashed px-3 py-2 text-ui leading-relaxed wrap-break-word",
        className,
      )}
    >
      {detail ? (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((was) => !was)}
          className="hover:text-foreground focus-visible:ring-ring/50 -m-1 flex w-[calc(100%+0.5rem)] items-center gap-2 rounded-md p-1 text-start outline-none focus-visible:ring-2"
        >
          <BellRing className="text-kith/80 size-3.5 shrink-0" aria-hidden />
          <span className="text-foreground/80 min-w-0 flex-1 truncate font-medium">{headline}</span>
          <span className="text-muted-foreground/80 text-ui-xs">{open ? "Hide" : "Details"}</span>
          <ChevronRight
            className={cn("size-3.5 shrink-0 transition-transform duration-150", open && "rotate-90")}
            aria-hidden
          />
        </button>
      ) : (
        <div className="flex items-center gap-2">
          <BellRing className="text-kith/80 size-3.5 shrink-0" aria-hidden />
          <span className="text-foreground/80 min-w-0 flex-1 font-medium">{headline}</span>
        </div>
      )}
      {open && detail ? (
        // `max-h` + scroll: the detail is a process's output, and an expanded wake should not
        // become the very wall of log it was folded to avoid.
        <div className="border-border/60 mt-2 max-h-72 overflow-auto border-t pt-2 [&_pre]:text-ui-xs">
          <Markdown>{detail}</Markdown>
        </div>
      ) : null}
    </div>
  );
};
