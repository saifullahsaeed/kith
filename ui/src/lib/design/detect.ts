/**
 * Whether a file is a thing the design editor can open.
 *
 * This is the whole of the feature's "how does a design get created" story, and it is
 * deliberately nothing: there is no design tool, no `kind: "design"`, no migration and no enum
 * for him to pick the right member of. He writes an HTML file and shows it, and the editor
 * notices. (It was "attaches it to a task", which is why `kind` is still an argument: an old
 * `add_deliverable` result says `file`, `text` or `link`.)
 *
 * That choice is the lesson of `delegate_subtask`, which shipped complete and was never called,
 * against the (since retired) ```html canvas, which worked the day it landed because the fence
 * was already what he wrote. A surface that requires wanting a new shape does not get used; one
 * that recognises the shape already being produced does.
 *
 * Judged on the path rather than the contents. A design arrives as a path and a title, and reading every file to decide
 * which buttons to draw would be a request per row for a question whose answer is usually no. The
 * page itself reads the file and says what it found, which is where a wrong guess is cheap.
 */

/** Extensions a design lives in. Only HTML: the document format *is* the dialect. */
const DESIGN_SUFFIX = /\.html?$/i;

export function looksLikeADesign(kind: string, content: string): boolean {
  if (kind !== "file") return false;
  const path = content.trim();
  if (!path || path.length > 400) return false;
  return DESIGN_SUFFIX.test(path);
}
