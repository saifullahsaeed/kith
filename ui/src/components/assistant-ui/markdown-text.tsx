"use client";

import "@assistant-ui/react-markdown/styles/dot.css";

import {
  type CodeHeaderProps,
  MarkdownTextPrimitive,
  unstable_memoizeMarkdownComponents as memoizeMarkdownComponents,
  useIsMarkdownCodeBlock,
} from "@assistant-ui/react-markdown";
import { MARKDOWN_PLUGINS, mayHaveMaths, useMathsRehype } from "@/lib/markdown-plugins";
import { useAuiState } from "@assistant-ui/react";
import { type FC, type ReactNode, memo, useState } from "react";
import { CheckIcon, CopyIcon } from "lucide-react";

import { MarkdownPicture } from "@/components/assistant-ui/inline-picture";
import { MermaidBlock } from "@/components/assistant-ui/mermaid-diagram";
import { RunBlock } from "@/components/assistant-ui/run-block";
import { TooltipIconButton } from "@/components/assistant-ui/tooltip-icon-button";
import { WideTable } from "@/components/ui/wide-table";
import { copyText, linkTarget, looksLikeHisFile, useOpenable } from "@/lib/files";
import { useOpenFile } from "@/lib/file-panel";
import { grammarFor, highlight } from "@/lib/highlight";
import { hasClosed, isShell } from "@/lib/terminals";
import { cn } from "@/lib/utils";

/** A ```mermaid fence is a picture, not a listing — see `mermaid-diagram.tsx`.
 *
 *  `CodeHeader: null` goes with it. The header is the bar that says "mermaid" with a copy
 *  button, which is right above a block of source and wrong above a drawing: it labels the
 *  picture with the name of the language it is not showing you. Copy lives on the diagram's
 *  own hover toolbar instead, next to the control for making it bigger. */
const byLanguage = {
  mermaid: { SyntaxHighlighter: MermaidBlock, CodeHeader: () => null },
  /* No `html` entry, on purpose. An ```html fence used to run as a live sealed page (the "canvas").
   * It was retired: a screen belongs on the canvas that is the board — a file on a task, shown
   * with `show_canvas`, editable — and a second HTML renderer inline in the reply competed with
   * it. An ```html fence is now what every other fence is: source. */
};

const MarkdownTextImpl = () => {
  // A boolean through the selector, so a streamed token re-renders this only when it flips.
  const maths = useAuiState((s) => s.part.type === "text" && mayHaveMaths(s.part.text));
  const rehype = useMathsRehype(maths);
  return (
    <MarkdownTextPrimitive
      remarkPlugins={MARKDOWN_PLUGINS} rehypePlugins={rehype}
      className="aui-md"
      components={defaultComponents}
      componentsByLanguage={byLanguage}
      defer
    />
  );
};

export const MarkdownText = memo(MarkdownTextImpl);

/**
 * The bar above a fenced block: what language it is, and a button to take it.
 *
 * The copy button did nothing at all — no clipboard write, no tick, no error in the console.
 * It went through assistant-ui's `navigator.clipboard.writeText` with the rejection handler
 * written as `() => {}`, so the one thing that reliably happens in an Electron webview —
 * `writeText` rejecting with `NotAllowedError` — was caught and dropped on the floor. Confirmed
 * by driving the real page: the write rejects, the icon never swaps, and nothing is logged.
 *
 * `copyText` is the path the rest of the app already copies through. It tries the async
 * clipboard, falls back to `execCommand` on a different permission route, and returns whether
 * either actually worked. The identical fix is described at length above `CopyReply` in
 * `thread.tsx` — it was made for the reply button and never reached this one.
 *
 * The tick is shown only on a `true`. A checkmark over an empty clipboard is worse than a button
 * that visibly fails, because you only find out later, from the thing you pasted.
 */
const CodeHeader: FC<CodeHeaderProps> = ({ language, code }) => {
  const [isCopied, setIsCopied] = useState(false);
  // The turn rather than the part: a part's own status never reads "running" here.
  const writing = useAuiState(
    (s) =>
      (s.message.status?.type === "running" || (s.thread.isRunning && s.message.isLast)) &&
      s.part.type === "text" &&
      !hasClosed(code, s.part.text),
  );
  const onCopy = () => {
    if (!code || isCopied) return;
    void copyText(code).then((ok) => {
      if (!ok) return;
      setIsCopied(true);
      setTimeout(() => setIsCopied(false), 2000);
    });
  };

  return (
    <div className="aui-code-header-root border-border/50 bg-muted/50 mt-3 flex items-center justify-between rounded-t-xl border border-b-0 px-3.5 py-1.5 text-xs">
      <span className="aui-code-header-language text-muted-foreground font-medium lowercase">
        {language}
      </span>
      <span className="flex min-w-0 items-center gap-1">
        {/* Not until it has all arrived: half a command is a different command. */}
        {code && !writing && isShell(language) ? <RunBlock code={code} /> : null}
        <TooltipIconButton tooltip="Copy" onClick={onCopy}>
          {!isCopied && <CopyIcon className="animate-in zoom-in-75 fade-in duration-150" />}
          {isCopied && <CheckIcon className="animate-in zoom-in-50 fade-in duration-200 ease-out" />}
        </TooltipIconButton>
      </span>
    </div>
  );
};


/**
 * A path he wrote, offered as a click only once something is known to be at the end of it.
 *
 * Two screenshots produced this. One opened on a screen that had been written into a different
 * trial folder; one on a design system whose name seven files answered to. Both were fixed
 * where they landed — a panel instead of red text, a list instead of a dead sentence — and both
 * were still a link that went nowhere, which is the complaint underneath both of them.
 *
 * `linkTarget` routes every path-shaped thing he writes into the viewer deliberately, because
 * the alternative is the browser resolving it against this origin and opening a second copy of
 * the app. That was a choice between two bad answers. Asking first is the third: `useOpenable`
 * puts the question to the server, which is the only side that knows where his files are.
 *
 * Unknown renders as a link. The answer is usually yes, the window is one request wide, and
 * starting every mention as plain text would make each one visibly become a link a moment
 * later — a flicker on every message, to spare the rare click that was going to land on an
 * explanation anyway.
 */
function FileLink({
  path,
  className,
  plain,
  children,
}: {
  path: string;
  /** How it looks when it is a link. */
  className: string;
  /** How it looks when it is not — the same shape, without the affordance. */
  plain: string;
  children: ReactNode;
}) {
  const openFile = useOpenFile();
  const openable = useOpenable(path);

  if (openable === "no") {
    return (
      <span className={plain} title={`There's no ${path.trim()}`}>
        {children}
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={() => openFile(path)}
      title={`Open ${path.trim()}`}
      className={className}
    >
      {children}
    </button>
  );
}

const defaultComponents = memoizeMarkdownComponents({
  h1: ({ className, ...props }) => (
    <h1
      className={cn(
        "aui-md-h1 mt-5 mb-2 scroll-m-20 text-xl font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h2: ({ className, ...props }) => (
    <h2
      className={cn(
        "aui-md-h2 mt-5 mb-2 scroll-m-20 text-lg font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h3: ({ className, ...props }) => (
    <h3
      className={cn(
        "aui-md-h3 mt-4 mb-1.5 scroll-m-20 text-base font-semibold first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h4: ({ className, ...props }) => (
    <h4
      className={cn(
        "aui-md-h4 mt-3.5 mb-1 scroll-m-20 text-base font-medium first:mt-0 last:mb-0",
        className,
      )}
      {...props}
    />
  ),
  h5: ({ className, ...props }) => (
    <h5
      className={cn("aui-md-h5 mt-3 mb-1 text-sm font-semibold first:mt-0 last:mb-0", className)}
      {...props}
    />
  ),
  h6: ({ className, ...props }) => (
    <h6
      className={cn("aui-md-h6 mt-3 mb-1 text-sm font-medium first:mt-0 last:mb-0", className)}
      {...props}
    />
  ),
  p: ({ className, ...props }) => (
    <p className={cn("aui-md-p my-3 leading-relaxed first:mt-0 last:mb-0", className)} {...props} />
  ),
  a: function Anchor({ className, href, children, ...props }) {
    const style = cn(
      "aui-md-a text-primary hover:text-primary/80 underline underline-offset-2",
      className,
    );

    // A link to something he wrote opens it here, rather than being handed to the browser.
    //
    // It was an ordinary anchor, so `[diagram-test.mmd](diagram-test.mmd)` — which is how he
    // hands over a file he just made — rendered as a link to a relative URL. Electron routes
    // navigation out to the default browser, so the best case was the system opening a path
    // that means nothing outside this app, and the usual case was a click that did nothing at
    // all. The viewer this opens is the same one an inline `path` mention already used; only
    // the anchor was missing it.
    //
    // Which shapes count is `linkTarget`'s call now, and it decides the opposite way round:
    // the browser gets a link only when it is really a web address. Recognising *file* shapes
    // and defaulting the rest to `<a>` left every unrecognised one — an absolute path, a
    // `file:` URL — falling through to a browser that resolves it against this origin and
    // serves it the app. See `lib/files.ts`.
    const target = href ? linkTarget(href) : null;
    if (target?.kind === "file") {
      return (
        <FileLink path={target.path} className={style} plain="aui-md-a">
          {children}
        </FileLink>
      );
    }
    // A same-page jump stays in the page: `target="_blank"` on one opens a second copy of the
    // app scrolled to a heading.
    if (target?.kind === "anchor") {
      return (
        <a className={style} href={href} {...props}>
          {children}
        </a>
      );
    }
    // A real address. `noreferrer` because these are ones he found, not ones the person
    // chose to visit.
    return (
      <a className={style} href={href} target="_blank" rel="noreferrer" {...props}>
        {children}
      </a>
    );
  },
  // A picture he embeds, `![caption](path)`, drawn here and opening full screen — see
  // `inline-picture.tsx` for why a bare `<img>` was a broken icon every time.
  img: ({ src, alt }) => <MarkdownPicture src={typeof src === "string" ? src : undefined} alt={alt} />,
  blockquote: ({ className, ...props }) => (
    <blockquote
      className={cn(
        "aui-md-blockquote border-muted-foreground/30 text-muted-foreground my-3 border-s-2 ps-4",
        className,
      )}
      {...props}
    />
  ),
  ul: ({ className, ...props }) => (
    <ul
      className={cn(
        "aui-md-ul marker:text-muted-foreground my-3 ms-5 list-disc [&>li]:mt-1",
        className,
      )}
      {...props}
    />
  ),
  ol: ({ className, ...props }) => (
    <ol
      className={cn(
        "aui-md-ol marker:text-muted-foreground my-3 ms-5 list-decimal [&>li]:mt-1",
        className,
      )}
      {...props}
    />
  ),
  hr: ({ className, ...props }) => (
    <hr className={cn("aui-md-hr border-muted-foreground/20 my-3", className)} {...props} />
  ),
  // The look lives in `.kith-table` in index.css, shared with the file viewer and your own
  // bubbles. What was here was assistant-ui's stock styling, whose `w-full` is why a wide
  // table crushed its columns instead of scrolling.
  table: ({ className, ...props }) => (
    <WideTable>
      <table className={cn("aui-md-table", className)} {...props} />
    </WideTable>
  ),
  th: ({ className, ...props }) => <th className={cn("aui-md-th", className)} {...props} />,
  td: ({ className, ...props }) => <td className={cn("aui-md-td", className)} {...props} />,
  tr: ({ className, ...props }) => <tr className={cn("aui-md-tr", className)} {...props} />,
  li: ({ className, ...props }) => (
    <li className={cn("aui-md-li leading-relaxed", className)} {...props} />
  ),
  strong: ({ className, ...props }) => (
    <strong className={cn("aui-md-strong font-semibold", className)} {...props} />
  ),
  sup: ({ className, ...props }) => (
    <sup className={cn("aui-md-sup [&>a]:text-xs [&>a]:no-underline", className)} {...props} />
  ),
  pre: ({ className, ...props }) => (
    <pre
      className={cn(
        "aui-md-pre border-border/50 bg-muted/30 overflow-x-auto rounded-t-none rounded-b-xl border border-t-0 p-3.5 text-ui leading-relaxed",
        className,
      )}
      {...props}
    />
  ),
  code: function Code({ className, children, ...props }) {
    const isCodeBlock = useIsMarkdownCodeBlock();
    const text = typeof children === "string" ? children : "";

    // A path he wrote in backticks becomes something you can click. Only inline code,
    // and only a recognised file shape — see lib/files.ts for why scanning prose or
    // fenced blocks would be worse than not doing this at all.
    if (!isCodeBlock && looksLikeHisFile(text)) {
      return (
        <FileLink
          path={text}
          className="aui-md-file-mention bg-muted text-foreground decoration-muted-foreground/50 hover:text-kith hover:decoration-kith hover:bg-kith-soft cursor-pointer rounded-sm px-1 py-px font-mono text-[0.85em] underline decoration-dotted underline-offset-[3px] transition-colors"
          plain="aui-md-file-mention bg-muted text-muted-foreground rounded-sm px-1 py-px font-mono text-[0.85em]"
        >
          {children}
        </FileLink>
      );
    }

    // A fenced block, coloured. The file viewer has coloured code since it was written; a reply
    // containing the same JSON rendered as flat grey. `language-<name>` is what the fence's info
    // string becomes.
    //
    // Only a language hljs actually knows. Guessing is not the fallback here — a chat block
    // re-renders on every token, and detection both costs 24x more and changes its mind as the
    // block grows, so an unlabelled block stays plain rather than flickering. See `grammarFor`.
    const grammar = isCodeBlock ? grammarFor(/language-([\w-]+)/.exec(className ?? "")?.[1]) : null;
    if (grammar && text) {
      return (
        <code
          className={cn("hljs font-mono", className)}
          {...props}
          dangerouslySetInnerHTML={{ __html: highlight(text, grammar) }}
        />
      );
    }

    return (
      <code
        className={cn(
          !isCodeBlock &&
            "aui-md-inline-code bg-muted rounded-sm px-1 py-px font-mono text-[0.85em]",
          className,
        )}
        {...props}
      >
        {children}
      </code>
    );
  },
  CodeHeader,
});
