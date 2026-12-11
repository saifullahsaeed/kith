/**
 * The sentences the harness opens a woken turn with, recognised wherever they land.
 *
 * `server/kith/services/scheduler.py` writes these (`DUE`, `FINISHED`) when a reminder fires or a
 * background job finishes. A wake that starts its own turn is recorded as a `system` message and
 * drawn as one. A wake that lands while a turn is already running goes in as a *steer*, and the
 * steer path records every steer as `user` — so those arrived in the thread as something you had
 * said, in your bubble, often followed by fifteen lines of a process's log.
 *
 * Recognising the words is the only fix for the transcripts already written that way; the server
 * should also stop writing them as `user`, and when it does this keeps working unchanged.
 */
const OPENERS = [
  "One of your reminders just fired.",
  "Something you started in the background has finished.",
] as const;

/** Whether `text` is a harness wake line rather than something a person typed. */
export function isHarnessLine(text: string): boolean {
  const start = text.trimStart();
  return OPENERS.some((opener) => start.startsWith(opener));
}

/**
 * The wake split for showing: one line that says what happened, and the notes under it (the
 * reminder's text, the finished command and its last output), which are detail.
 *
 * The line names its subject — which reminder, which task — because "a reminder fired" on its own
 * hides the one thing you would want from it. The instruction to the model that follows the
 * opener ("Check on it and tell them…") is dropped: it is addressed to him, and it is the same
 * words every time.
 */
export function harnessSummary(text: string): { headline: string; detail: string } {
  const start = text.trimStart();
  const opener = OPENERS.find((one) => start.startsWith(one));
  if (!opener) return { headline: start, detail: "" };
  const rest = start.slice(opener.length);
  const gap = rest.search(/\n\s*\n/);
  const detail = gap === -1 ? "" : rest.slice(gap).trim();
  // The scheduler writes one top-level `- ` line per thing that happened.
  const notes = detail
    .split(/\n(?=- )/)
    .map((one) => one.replace(/^- /, "").trim())
    .filter(Boolean);
  const more = notes.length > 1 ? ` (+${notes.length - 1} more)` : "";
  if (opener.startsWith("One of your reminders")) {
    const first = plain(notes[0]?.split("\n")[0] ?? "");
    return { headline: first ? `Reminder: ${first}${more}` : "A reminder fired", detail };
  }
  const task = /The background task `([^`]+)`[\s\S]*?\)\s+(finished|failed with exit code (-?\d+))/.exec(notes[0] ?? "");
  if (!task) return { headline: "A background task finished", detail };
  const how = task[3] !== undefined ? `failed (exit ${task[3]})` : "finished";
  return { headline: `${task[1]} ${how}${more}`, detail };
}

/** A note's first line as words: no backticks, emphasis or link syntax in a one-line headline. */
function plain(line: string): string {
  return line
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[`*_]/g, "")
    .trim();
}
