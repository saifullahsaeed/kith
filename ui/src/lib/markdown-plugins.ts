import { useEffect, useSyncExternalStore } from "react";
import type { PluggableList } from "unified";
import remarkGfm from "remark-gfm";
import { remarkBr } from "@/lib/remark-br";
import { remarkTexSymbols, symbolsOnly } from "@/lib/remark-tex-symbols";

/**
 * The remark plugins, in one place, because there are four renderers and they had drifted.
 *
 * His replies, a file in the viewer (block and inline), and your own message bubble all render
 * the same markdown, and the list was written out separately at each call site. The bubble had
 * fallen a plugin behind — `<br>` inside a table you composed arrived as the literal text
 * `<br>`, in the one renderer whose input is a rich editor that can make tables.
 *
 * A shared const rather than four arrays that have to be remembered together.
 */
export const MARKDOWN_PLUGINS = [remarkGfm, remarkBr, remarkTexSymbols];

/**
 * Typesetting for the maths `remarkTexSymbols` lifted out — fetched the first time a message
 * needs it, not with the app.
 *
 * Split from the remark list because these run on the other side of the pipeline: remark shapes
 * the markdown, rehype shapes the HTML it became. `rehype-katex` looks for the `math-inline`
 * spans the remark plugin emits and replaces them with typeset output.
 *
 * KaTeX is about 260 KB of script plus its stylesheet, and it was in the entry chunk, parsed on
 * every launch, for maths that appears in roughly one message in eight hundred (see
 * `remark-tex-symbols`). So it loads on first sight of a span that could be maths, once, and
 * every renderer showing maths re-renders when it lands. Until then a formula shows as its
 * source — the same thing it showed when KaTeX was missing altogether, for the moment it takes
 * to read a local file.
 *
 * The stylesheet comes with it, from the same package the renderer resolves to (`vite.config`
 * dedupes `katex`): the global CSS used to carry KaTeX 0.18's sheet while `rehype-katex` drew
 * with its own nested 0.16, two versions of one layout.
 */
const NONE: PluggableList = [];
let typesetter: PluggableList | null = null;
let loading: Promise<void> | null = null;
const waiting = new Set<() => void>();

function loadTypesetter(): void {
  loading ??= Promise.all([import("rehype-katex"), import("katex/dist/katex.min.css")])
    .then(([module]) => {
      typesetter = [module.default];
      for (const notify of waiting) notify();
    })
    .catch(() => {
      // Offline chunk, a stale build after an update: the maths stays as source, which still
      // reads, and the next message that needs it tries again.
      loading = null;
    });
}

function subscribe(notify: () => void): () => void {
  waiting.add(notify);
  return () => waiting.delete(notify);
}

const isLoaded = () => typesetter !== null;

/**
 * Whether `text` could contain a span `remarkTexSymbols` turns into maths: a `$$…$$` block, or a
 * `$…$` span carrying one of its markers that is not a lone symbol. `$\to$`, the commonest span by
 * far, becomes a plain → without KaTeX, so it does not fetch it. Otherwise loose on purpose — a
 * false yes costs one fetch, once; a false no would leave a formula untypeset.
 */
export function mayHaveMaths(text: string): boolean {
  if (!text.includes("$")) return false;
  if (text.includes("$$")) return true;
  for (const span of text.matchAll(/\$([^$\n]{1,200})\$/g)) {
    if (/[\\^_]/.test(span[1]) && symbolsOnly(span[1]) === null) return true;
  }
  return false;
}

/** The rehype plugins for a message whose text is `text`. */
export function useMarkdownRehype(text: string): PluggableList {
  return useMathsRehype(mayHaveMaths(text));
}

/** The rehype plugins, when the caller has already worked out whether there is maths. */
export function useMathsRehype(maths: boolean): PluggableList {
  const loaded = useSyncExternalStore(subscribe, isLoaded, isLoaded);
  useEffect(() => {
    if (maths && !isLoaded()) loadTypesetter();
  }, [maths]);
  return maths && loaded && typesetter ? typesetter : NONE;
}
