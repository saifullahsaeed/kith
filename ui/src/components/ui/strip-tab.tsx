import { X } from "lucide-react";

import { cn } from "@/lib/utils";

/**
 * One tab in a strip inside the column: a file open beside a chat, a terminal.
 *
 * Closed by its ×, by the middle button, or by Delete while it has the keyboard — the ways an
 * editor's tab closes.
 */
export function StripTab({
  selected,
  onSelect,
  onClose,
  closeLabel,
  title,
  children,
  className,
  ...rest
}: {
  selected: boolean;
  onSelect: () => void;
  onClose?: () => void;
  /** What the × does, when that is more than closing a view. */
  closeLabel?: string;
  title: string;
  children: React.ReactNode;
} & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      {...rest}
      role="tab"
      aria-selected={selected}
      tabIndex={selected ? 0 : -1}
      title={title}
      onClick={onSelect}
      onAuxClick={(event) => {
        if (event.button === 1 && onClose) {
          event.preventDefault();
          onClose();
        }
      }}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelect();
        } else if ((event.key === "Delete" || event.key === "Backspace") && onClose) {
          event.preventDefault();
          onClose();
        }
      }}
      className={cn(
        "group/strip relative flex max-w-[180px] shrink-0 cursor-default items-center gap-1.5 ps-3 text-ui-sm whitespace-nowrap transition-colors select-none",
        onClose ? "pe-1.5" : "pe-3",
        "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none focus-visible:ring-inset",
        selected ? "text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-accent/40",
        className,
      )}
    >
      {children}
      {onClose ? (
        <button
          type="button"
          tabIndex={-1}
          aria-label={closeLabel ?? `Close ${title}`}
            title={closeLabel}
          onClick={(event) => {
            event.stopPropagation();
            onClose();
          }}
          className={cn(
            "hover:bg-accent flex size-[18px] shrink-0 items-center justify-center rounded transition-opacity",
            selected ? "opacity-70 hover:opacity-100" : "opacity-0 group-hover/strip:opacity-70 hover:opacity-100",
          )}
        >
          <X className="size-3" aria-hidden />
        </button>
      ) : null}
      {selected ? <span aria-hidden className="bg-foreground/80 absolute inset-x-2 bottom-0 h-[2px] rounded-full" /> : null}
    </div>
  );
}
