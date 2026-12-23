/**
 * The part of a reply worth hearing.
 *
 * His replies are written to be read: a table, a fenced block of code and a path with four
 * slashes in it are all fine on a screen and all noise in a voice. So what is read out is the
 * opening of the reply — the plain paragraphs it starts with — and it stops at the first thing
 * that only makes sense to look at. A turn that was spoken tells him as much (see
 * `session_context.spoken` on the server), so the opening is usually the answer.
 *
 * Pure, so the rules are a test file rather than something to listen for.
 */

/** As much as is read out. About forty seconds of speech: past that it is a lecture, and the
 *  rest is on screen anyway. */
export const MAX_SPOKEN = 700;

export interface Speakable {
  /** What to say. Empty when the reply has nothing sayable in it. */
  text: string;
  /** There is more to the reply than was said. */
  more: boolean;
}

const FENCE = /^\s*(```|~~~)/;
const HEADING = /^\s{0,3}#{1,6}\s+/;
const RULE = /^\s{0,3}(?:[-*_]\s*){3,}$/;
const TABLE = /^\s*\|.*\|\s*$/;
const ITEM = /^\s*(?:[-*+]|\d+[.)])\s+/;

export function speakable(markdown: string, limit: number = MAX_SPOKEN): Speakable {
  const paragraphs: string[] = [];
  let more = false;
  let stopped = false;

  for (const block of blocks(markdown)) {
    if (stopped) {
      more = true;
      break;
    }
    const lines = block.split("\n");
    const first = lines[0] ?? "";
    if (FENCE.test(first) || lines.some((line) => TABLE.test(line))) {
      stopped = true;
      more = true;
      continue;
    }
    if (RULE.test(first)) continue;
    // A heading is a label for the eye. What it labels is still said.
    const body = HEADING.test(first) ? lines.slice(1) : lines;
    if (body.length === 0) continue;
    if (body.some((line) => ITEM.test(line))) {
      // A list of two or three short things is a sentence; a longer one is a thing to look at.
      const items = body.filter((line) => ITEM.test(line));
      const lead = body.filter((line) => !ITEM.test(line) && line.trim());
      if (items.length > 3 || items.some((item) => item.length > 160)) {
        if (lead.length) paragraphs.push(plain(lead.join(" ")));
        stopped = true;
        more = true;
        continue;
      }
      paragraphs.push(plain([...lead, ...items.map((item) => closed(item.replace(ITEM, "")))].join(" ")));
      continue;
    }
    paragraphs.push(plain(body.join(" ")));
  }

  let text = "";
  for (const sentence of sentences(paragraphs.filter(Boolean).join(" "))) {
    if (text && text.length + sentence.length + 1 > limit) {
      more = true;
      break;
    }
    text = text ? `${text} ${sentence}` : sentence;
  }
  if (text.length > limit) {
    // One sentence longer than the whole allowance: cut at a word, and say there is more.
    text = `${text.slice(0, limit).replace(/\s+\S*$/, "")}…`;
    more = true;
  }
  return { text, more };
}

/** What is said in the end: the opening, and a word that there is more when there is. */
export function spokenReply(markdown: string): string {
  const { text, more } = speakable(markdown);
  if (!text) return more ? "It's on screen." : "";
  return more ? `${text} The rest is on screen.` : text;
}

/** Blank-line-separated blocks, with a fenced block kept whole however many blank lines it has. */
function blocks(markdown: string): string[] {
  const out: string[] = [];
  let current: string[] = [];
  let fence = "";
  const flush = () => {
    if (current.some((line) => line.trim())) out.push(current.join("\n").trim());
    current = [];
  };
  for (const line of markdown.replace(/\r\n?/g, "\n").split("\n")) {
    const opened = line.match(FENCE)?.[1];
    if (fence) {
      current.push(line);
      if (opened === fence) {
        fence = "";
        flush();
      }
      continue;
    }
    if (opened) {
      flush();
      fence = opened;
      current.push(line);
      continue;
    }
    if (!line.trim()) flush();
    else current.push(line);
  }
  flush();
  return out;
}

/** Markdown's marks taken off, and the things a voice cannot say replaced with ones it can. */
function plain(text: string): string {
  return text
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/<https?:\/\/[^>]+>/g, "a link")
    .replace(/https?:\/\/\S+/g, "a link")
    .replace(/<\/?[a-z][^>]*>/gi, "")
    .replace(/`([^`]+)`/g, (_all, code: string) => sayable(code))
    .replace(/(\*\*|__)(.+?)\1/g, "$2")
    .replace(/(^|[\s(])[*_]([^*_\n]+)[*_](?=[\s).,;:!?]|$)/g, "$1$2")
    .replace(/~~(.+?)~~/g, "$1")
    .replace(/^\s*>\s?/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Inline code as a word: a path is its last part, and nobody wants the slashes read out. */
function sayable(code: string): string {
  const trimmed = code.trim();
  if (/^[\w.@~-]*(?:\/[\w.@-]+)+\/?$/.test(trimmed)) return trimmed.replace(/\/$/, "").split("/").pop() ?? trimmed;
  return trimmed;
}

/** With a full stop if it had no ending of its own, so list items do not run together. */
function closed(text: string): string {
  const trimmed = text.trim();
  return /[.!?:;…]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** Sentences, split after `.`, `!`, `?` or `…` followed by a space and a capital or a quote —
 *  which keeps "thread.tsx", "v0.11.0" and "e.g. this" whole. */
export function sentences(text: string): string[] {
  const out: string[] = [];
  let from = 0;
  const end = /[.!?…]+["')\]]*\s+(?=["'([]?[A-Z0-9])/g;
  for (let found = end.exec(text); found; found = end.exec(text)) {
    const at = found.index + found[0].length;
    const piece = text.slice(from, at).trim();
    if (piece) out.push(piece);
    from = at;
  }
  const rest = text.slice(from).trim();
  if (rest) out.push(rest);
  return out;
}

/**
 * A reply cut into the pieces it is spoken in.
 *
 * The first is short, so the first sound comes back quickly; the rest are longer, so there are
 * fewer joins to hear. Each is made while the one before it plays.
 */
export function spokenPieces(text: string, first = 140, then = 420): string[] {
  const out: string[] = [];
  let current = "";
  for (const sentence of sentences(text)) {
    const room = out.length === 0 ? first : then;
    if (current && current.length + sentence.length + 1 > room) {
      out.push(current);
      current = sentence;
    } else {
      current = current ? `${current} ${sentence}` : sentence;
    }
  }
  if (current) out.push(current);
  return out;
}

/** A message part, as much of one as this needs. */
type Part = { type: string; text?: string };

/**
 * The answer in a finished turn: the prose after his last tool call.
 *
 * A turn is sentence, call, sentence, call, and then what he has to say. The sentences on the
 * way are narration of work already visible on screen; read out one after another they are a
 * minute of "now I'll check the tests". What comes after the last call is what the turn was for.
 */
export function finalAnswer(parts: readonly Part[]): string {
  let from = 0;
  parts.forEach((part, index) => {
    if (part.type === "tool-call") from = index + 1;
  });
  return parts
    .slice(from)
    .filter((part) => part.type === "text" && part.text)
    .map((part) => part.text)
    .join("\n\n")
    .trim();
}
