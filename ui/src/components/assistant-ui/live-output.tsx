import { cn } from "@/lib/utils";

/** How many of the latest lines a running command shows. Enough to see what it is doing — which
 *  test, which file, which step of the build — and few enough that a row stays a row. */
export const LIVE_LINES = 8;

/**
 * The last `count` lines as a terminal would show them.
 *
 * A carriage return without a newline is a line being rewritten — a progress bar, a spinner,
 * `npm install`'s counter — so only what follows the last `\r` on a line is what is on screen.
 * A trailing newline is the end of a line, not an empty one after it.
 */
export function tailLines(text: string, count = LIVE_LINES): string[] {
  const lines = text
    .replace(/\r\n/g, "\n")
    .split("\n")
    .map((line) => line.slice(line.lastIndexOf("\r") + 1));
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  return lines.slice(-count);
}

/** The output a running tool part carries, if any. See `adapter.ts`, which puts it there. */
export function liveOutputOf(artifact: unknown): string {
  if (!artifact || typeof artifact !== "object") return "";
  const output = (artifact as { output?: unknown }).output;
  return typeof output === "string" ? output : "";
}

/**
 * What a command is printing, while it runs: its latest lines, under its row.
 *
 * A long command was a spinner and a name until it returned — a two-minute build and a hung one
 * looked the same. Lines are kept one each and cut at the edge rather than wrapped, so the box is
 * the same height however wide the output is, and the newest line is always the bottom one.
 */
export function LiveOutput({ text, className }: { text: string; className?: string }) {
  const lines = tailLines(text);
  if (!lines.length) return null;
  return (
    <div
      data-slot="tool-live-output"
      aria-live="off"
      className={cn(
        "border-border/60 text-muted-foreground/80 ms-1.5 mb-1 border-s ps-4 font-mono text-ui-2xs leading-relaxed",
        className,
      )}
    >
      {lines.map((line, index) => (
        <div
          // Position from the bottom: the newest line keeps its key as older ones scroll away.
          key={lines.length - index}
          className={cn("truncate whitespace-pre", index === lines.length - 1 && "text-foreground/80")}
        >
          {line || " "}
        </div>
      ))}
    </div>
  );
}
