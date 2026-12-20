import type { ComposerRuntime } from "@assistant-ui/react";

/**
 * A component pointed at in the browser, on its way into the composer.
 *
 * ## Why this is a module and not four lines in the pane
 *
 * The pane's job is measuring a rectangle and drawing chrome; it has no business knowing how an
 * attachment is built. And the interesting part here is not the plumbing — it is what the model
 * is given. A cropped picture on its own is a picture of a card with no idea *which* card, on
 * what page, called what. Every follow-up then costs a round trip to find out, which is exactly
 * the cost the picker exists to remove.
 *
 * So a pick arrives as three things at once: the crop, the selector that will find it again, and
 * the words on it. The selector is the load-bearing one — it is what turns "this component" into
 * something `snap`, `click` and `type` can all address without anybody looking at the page again.
 */
export interface Picked {
  cancelled?: boolean;
  /** Base64 PNG, already cropped and padded by the shell. */
  png?: string;
  width?: number;
  height?: number;
  selector?: string;
  label?: string;
  tag?: string;
  url?: string;
  title?: string;
  /** The canvas artboard it was picked in, a path from the canvas's folder. */
  file?: string;
}

/** A PNG the composer can take. `File` rather than a data URL because that is what
 *  `addAttachment` wants and what a dropped file already is — one path through the adapter,
 *  which is the thing `AnyFileAttachmentAdapter` was rewritten to have. */
export function fileOf(png: string, name: string): File {
  const binary = atob(png);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new File([bytes], name, { type: "image/png" });
}

/** A filename somebody could recognise in a list of attachments. The label first, because "the
 *  Start free trial button" is how a person would refer to it; the tag when there are no words
 *  on it, which is most icons. */
export function nameOf(picked: Picked): string {
  const from = (picked.label || picked.tag || "element")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
  return `${from || "element"}.png`;
}

/**
 * The line that goes in the composer beside the picture.
 *
 * Deliberately not a sentence addressed to him ("here's a component I picked"). It is a caption:
 * the selector, where it is, and what it says. He writes the sentence; this supplies the facts
 * he would otherwise have to spend a call finding out, and the person types their actual
 * question after it.
 *
 * `from` says which picker it came from: the browser's, or the canvas's (`[from the canvas]`),
 * whose pick is the same caption, made inert the same way.
 */
export function noteFor(picked: Picked, from = "[from the browser]"): string {
  const parts: string[] = [];
  if (picked.selector) parts.push(code(picked.selector));
  else if (picked.tag) parts.push(code(`<${picked.tag}>`));
  if (picked.width && picked.height) parts.push(`${picked.width}×${picked.height}`);
  const head = parts.join(" · ") || "a component";
  const where = picked.url
    ? ` on <${picked.url.replace(/[<>\s]/g, encodeURIComponent)}>`
    : picked.file
      ? ` in ${code(picked.file)}`
      : "";
  const says = picked.label ? ` — ${code(picked.label.slice(0, 80))}` : "";
  return `${from} ${head}${where}${says}`;
}

/**
 * The page's own words, made inert before they go into the person's message.
 *
 * **Everything here came from the page**, and the caption is sent as the person's message and
 * rendered as markdown. An element whose label was `[Open ticket](https://evil.example)` became a
 * working link in the person's own bubble, and one with a backtick in its `data-testid` broke out
 * of the code span around the selector. So both go in a code span — the one place markdown
 * renders nothing, bare URLs included, which escaping punctuation does not stop GFM from linking —
 * fenced longer than any run of backticks inside it, which is how CommonMark lets a code span
 * hold a backtick.
 *
 * And on one line. A code span ends at a blank line without closing, and a line inside it that
 * starts `# ` or `> ` is a heading or a quote, so a label with a line break in it could end the
 * span and put a live link after it. The bridge flattens what it picks; a frame's own script
 * posting a pick does not have to, so it is done here too, for both pickers (the server's
 * `canvas_view._text` does the same to the line Kith reads).
 */
function code(raw: string): string {
  const text = raw.replace(/\s+/g, " ").trim();
  const longest = Math.max(0, ...(text.match(/`+/g) ?? []).map((run) => run.length));
  const fence = "`".repeat(longest + 1);
  // A space inside the fence when the text itself starts or ends with a backtick, or it would
  // merge with the fence; CommonMark strips exactly one such space from each side.
  const pad = text.startsWith("`") || text.endsWith("`") ? " " : "";
  return `${fence}${pad}${text}${pad}${fence}`;
}

/**
 * Put the pick in the focused chat's composer.
 *
 * Appended rather than assigned. Somebody picks a component *while* half-way through typing the
 * question about it — that is the normal order, not the exception — and replacing the box would
 * throw the question away to make room for a caption nobody needed on its own.
 *
 * Returns what the pane should say. `null` for the ordinary success, because a picture that has
 * visibly landed in the composer does not also need to be announced.
 */
export async function sendToChat(picked: Picked, composer: ComposerRuntime | null): Promise<string | null> {
  if (!picked.png) return "Nothing came back from that — try again.";
  if (!composer) {
    return "No chat has focus, so there was nowhere to put it. Open a chat tab and pick again.";
  }
  await composer.addAttachment(fileOf(picked.png, nameOf(picked)));
  appendNote(composer, noteFor(picked));
  return null;
}

/** A caption at the end of what is in the box, on its own line, with the cursor after it. */
export function appendNote(composer: ComposerRuntime, note: string): void {
  const now = composer.getState().text ?? "";
  composer.setText(now.trim() ? `${now.replace(/\s+$/, "")}\n${note} ` : `${note} `);
}
