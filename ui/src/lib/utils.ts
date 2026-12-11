import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * `twMerge`, told about the app's own theme keys.
 *
 * It decides which classes conflict by recognising them, and a key it has never heard of is
 * guessed by shape: `text-ui-sm` looks like a text *colour*, so `cn("text-ui-sm",
 * "text-muted-foreground")` would drop the size as a losing colour and the label would render at
 * the inherited size. The type scale, the radius steps and the chrome heights are declared here
 * so they merge as what they are (see `index.css` → `@theme inline`).
 */
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["ui-2xs", "ui-xs", "ui-sm", "ui", "ui-lg"],
      spacing: ["bar", "toolbar", "strip", "row"],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
