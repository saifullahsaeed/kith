import { X } from "lucide-react";

/**
 * How a full-window screen says it can be put away: the Esc key, as a key, and an ×.
 *
 * The three screens that cover the window (Control panel, Settings, Context) each drew their own:
 * a key cap and an × in one, a bare × that turned red on hover in another (red is for deleting,
 * not leaving), and "Esc to close" in plain text in the third. One cluster, so the corner of the
 * window means the same thing whichever of them is up.
 */
export function ScreenClose({ onClose, label }: { onClose: () => void; label: string }) {
  return (
    <span className="flex shrink-0 items-center gap-1.5">
      <kbd
        aria-hidden
        className="text-muted-foreground/80 hidden h-[18px] items-center rounded-[5px] border border-[color-mix(in_oklab,var(--foreground)_14%,transparent)] px-[5px] font-mono text-ui-xs leading-none sm:inline-flex"
      >
        Esc
      </kbd>
      <button
        type="button"
        onClick={onClose}
        aria-label={label}
        title={`${label} (Esc)`}
        className="text-muted-foreground hover:bg-muted/60 hover:text-foreground focus-visible:ring-ring/50 flex size-[30px] items-center justify-center rounded-lg transition-colors outline-none focus-visible:ring-2"
      >
        <X className="size-4" />
      </button>
    </span>
  );
}
