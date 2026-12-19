/**
 * A picture over the whole window.
 *
 * Portalled to `<body>` on purpose: the browser pane hides its native view whenever something
 * portalled to the body paints over it (`browser-pane.tsx`, `portalOver`), so this covers a live
 * page too instead of being drawn under it.
 *
 * Fit to the window first; a click on the picture shows it at its own size, scrollable, and a
 * second click fits it again. A click anywhere else, Esc, or the × closes it.
 */
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { PanelRight, X, ZoomIn, ZoomOut } from "lucide-react";

import { IconButton } from "@/components/ui/icon-button";
import { useLightbox } from "@/lib/lightbox";
import { cn } from "@/lib/utils";

export function Lightbox() {
  const picture = useLightbox((state) => state.picture);
  const hide = useLightbox((state) => state.hide);
  const [actual, setActual] = useState(false);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const close = useRef<HTMLButtonElement | null>(null);

  // A new picture starts fitted, with its size unknown until it loads.
  const [shown, setShown] = useState(picture);
  if (shown !== picture) {
    setShown(picture);
    setActual(false);
    setSize(null);
  }

  useEffect(() => {
    if (!picture) return;
    const before = document.activeElement as HTMLElement | null;
    close.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // Taken here, so the column behind does not also read it as "put the panel back".
      event.preventDefault();
      event.stopPropagation();
      hide();
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      before?.focus?.();
    };
  }, [picture, hide]);

  if (!picture) return null;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label={picture.name}
      className="animate-in fade-in-0 fixed inset-0 z-[70] flex flex-col bg-black/90 duration-150"
    >
      <div className="window-drag-region window-controls-gap flex h-bar shrink-0 items-center gap-2 px-3 text-white/85">
        <div className="min-w-0 flex-1 truncate text-ui-sm">
          {picture.name}
          {size ? (
            <span className="ms-2 text-white/50 tabular-nums">
              {size.w.toLocaleString()} × {size.h.toLocaleString()}
            </span>
          ) : null}
        </div>
        <IconButton
          label={actual ? "Fit to the window" : "Actual size"}
          pressed={actual}
          onClick={() => setActual((was) => !was)}
          className="text-white/75 hover:bg-white/10 hover:text-white aria-pressed:bg-white/15 aria-pressed:text-white"
        >
          {actual ? <ZoomOut /> : <ZoomIn />}
        </IconButton>
        {picture.reveal ? (
          <IconButton
            label="Open beside the chat"
            onClick={() => {
              picture.reveal?.();
              hide();
            }}
            className="text-white/75 hover:bg-white/10 hover:text-white"
          >
            <PanelRight />
          </IconButton>
        ) : null}
        <IconButton
          ref={close}
          label="Close"
          onClick={hide}
          className="text-white/75 hover:bg-white/10 hover:text-white"
        >
          <X />
        </IconButton>
      </div>
      <div
        className={cn(
          "min-h-0 flex-1",
          actual ? "overflow-auto" : "flex items-center justify-center overflow-hidden p-6 pt-2",
        )}
        onClick={(event) => {
          if (event.target === event.currentTarget) hide();
        }}
      >
        <img
          src={picture.url}
          alt={picture.name}
          onLoad={(event) => setSize({ w: event.currentTarget.naturalWidth, h: event.currentTarget.naturalHeight })}
          onClick={() => setActual((was) => !was)}
          className={cn(
            "select-none",
            actual
              ? "m-auto block max-w-none cursor-zoom-out"
              : "max-h-full max-w-full cursor-zoom-in rounded-md object-contain shadow-2xl",
          )}
          draggable={false}
        />
      </div>
    </div>,
    document.body,
  );
}
