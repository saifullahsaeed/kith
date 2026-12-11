/**
 * The app's one square icon button.
 *
 * There were a dozen hand-rolled copies — `size-7 rounded-[7px]` in the column, `size-8
 * rounded-lg` in the viewer, `p-1 rounded` in the tab strip — each with its own idea of the muted
 * ink, the hover ground and the focus ring. One component, three sizes, and the icon inside is
 * sized by the button so a caller cannot get it wrong.
 */
import { forwardRef } from "react";
import type { ButtonHTMLAttributes } from "react";

import { cn } from "@/lib/utils";

const SIZES = {
  /** 24px — inside a row or a tab. */
  xs: "size-6 rounded-md [&_svg]:size-3.5",
  /** 28px — a toolbar. The default. */
  sm: "size-7 rounded-md [&_svg]:size-[15px]",
  /** 32px — the title bar. */
  md: "size-8 rounded-lg [&_svg]:size-4",
} as const;

export type IconButtonSize = keyof typeof SIZES;

export const IconButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & {
    /** What it does — its accessible name and its tooltip. */
    label: string;
    size?: IconButtonSize;
    /** A toggle that is on. */
    pressed?: boolean;
  }
>(function IconButton({ label, size = "sm", pressed, className, type = "button", ...props }, ref) {
  return (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      className={cn(
        "text-muted-foreground inline-flex shrink-0 cursor-pointer items-center justify-center transition-colors",
        "hover:bg-accent hover:text-foreground",
        "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none",
        "disabled:pointer-events-none disabled:opacity-40",
        pressed && "bg-accent text-foreground",
        SIZES[size],
        className,
      )}
      {...props}
    />
  );
});
