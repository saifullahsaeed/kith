/**
 * What he is looking at on the canvas, for the next message he sends.
 *
 * "Make this denser" has a "this", and the window knows what it is: the canvas in the chat's
 * column, its page, the artboards on screen and the ones selected, an element he picked inside
 * one, and what he did by hand since he last wrote (stickies, tweaks), and which frames are
 * broken. The adapter sends `canvasView("chat:" + id)` with each message, and the server makes it
 * one `[On the canvas …]` line ahead of his words (`server/kith/services/canvas_view.py`).
 *
 * **Only while the Canvas tab is in front.** The pane says it is on screen when it mounts and
 * takes that back when it goes, which is exactly when another tab is picked or the column closes;
 * then this is null and nothing is sent.
 *
 * **Not a store anyone renders from.** What is on screen changes with every pan, and nothing
 * draws from it: the adapter reads it once, at send. So it is plain module state, written by the
 * pane, the board and Play, and read here. The selection and the pick are the live view's
 * (`lib/canvas/store.ts`).
 */
import { useCanvas } from "@/lib/canvas/store";

/** What reaches the server as `canvasView`. */
export interface CanvasViewContext {
  /** The canvas's title. */
  canvas: string;
  /** The page's name, when the canvas has more than one; else "". */
  page: string;
  visible: string[];
  selected: string[];
  picked?: { file: string; selector: string; text: string };
  /** His stickies, new or changed, since his last message. */
  notes: string[];
  /** Artboards whose props he changed since his last message. */
  tweaks: string[];
  /** Artboards whose frame last said it had errors (or didn't draw). */
  errors: string[];
}

interface OnScreen {
  canvas: string;
  page: string;
  visible: string[];
  errors: Set<string>;
}

const onScreen = new Map<string, OnScreen>();
/** Kept apart from `onScreen`: a sticky written before he switched to another tab is still new
 *  when he comes back and writes. */
const since = new Map<string, { notes: string[]; tweaks: string[] }>();

function entry(host: string): OnScreen {
  let seen = onScreen.get(host);
  if (!seen) {
    seen = { canvas: "", page: "", visible: [], errors: new Set() };
    onScreen.set(host, seen);
  }
  return seen;
}

/** The pane is showing a canvas, called this, on this page (a name; "" for a canvas of one page). */
export function showingCanvas(host: string, canvas: string, page: string): void {
  const seen = entry(host);
  seen.canvas = canvas;
  seen.page = page;
}

/** The pane has gone: another tab is in front, the column closed, or another canvas replaces it. */
export function canvasGone(host: string): void {
  onScreen.delete(host);
}

/** Another canvas in this column: his stickies and tweaks were on the last one. */
export function canvasReplaced(host: string): void {
  since.delete(host);
}

/** The artboards on screen, in the canvas's order. (The board says so before the pane around it
 *  has said which canvas this is: a child's effects run first.) */
export function lookingAt(host: string, files: string[]): void {
  entry(host).visible = [...files];
}

/** What a frame last reported: errors, or none. */
export function frameErrors(host: string, file: string, broken: boolean): void {
  const { errors } = entry(host);
  if (broken) errors.add(file);
  else errors.delete(file);
}

function edits(host: string) {
  let held = since.get(host);
  if (!held) {
    held = { notes: [], tweaks: [] };
    since.set(host, held);
  }
  return held;
}

/** He wrote a sticky, or changed one's words. */
export function noteWritten(host: string, text: string): void {
  if (text) edits(host).notes.push(text);
}

/** He changed a prop of this artboard in Tweaks. */
export function tweaked(host: string, file: string): void {
  const held = edits(host);
  if (!held.tweaks.includes(file)) held.tweaks.push(file);
}

/** What the next message in this column should carry, or null when no canvas is on screen. */
export function canvasView(host: string): CanvasViewContext | null {
  const seen = onScreen.get(host);
  if (!seen?.canvas) return null;
  const view = useCanvas.getState().byHost[host];
  const held = since.get(host);
  const picked = view?.picked;
  return {
    canvas: seen.canvas,
    page: seen.page,
    visible: [...seen.visible],
    selected: [...(view?.selected ?? [])],
    ...(picked ? { picked: { file: picked.file, selector: picked.selector, text: picked.text } } : {}),
    notes: [...(held?.notes ?? [])],
    tweaks: [...(held?.tweaks ?? [])],
    errors: [...seen.errors],
  };
}

/** The view went with a message: what was new is not new on the next one. The pick was about
 *  that message, so it goes too; what is on screen and selected stays. */
export function viewSent(host: string): void {
  since.delete(host);
  if (useCanvas.getState().byHost[host]?.picked) useCanvas.getState().setPicked(host, undefined);
}
