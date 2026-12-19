import { useId, useLayoutEffect, useRef, useState, type FC, type ReactNode } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";

/**
 * A long message shown as its opening lines, with the rest one click away.
 *
 * An agent's report lands in the thread whole, as the reason for the turn after it, and reports
 * are long: across the first 530 they averaged 5,500 characters, 465 ran past 1,500 and the
 * longest was 33k. Drawn in full, one pushed Kith's own reply — the part that says what happens
 * next — several screens down, and a tree of agents reporting in turned the thread into a stack of
 * them. So a long one shows its first lines and folds the rest. Nothing is dropped; it is a click.
 *
 * Opening one must not move what you were reading. The thread follows its own bottom: when
 * content grows while you are at the end, it scrolls to the new end — so opening a report near the
 * bottom used to fling you past it, to the last line of the thread. `settle` puts the card back
 * where it was, after the thread has had its go.
 */

/** How much of a folded message shows, in px: about six lines of the thread's 13px type. */
export const FOLDED_HEIGHT = 128;

/** Only fold what runs well past that. Folding away two lines saves nothing and costs a click. */
export const FOLD_AFTER = 208;

/** Clear of the thread's faded top edge, when a folded card is brought back into view. */
const MARGIN = 24;

/**
 * Which long messages you opened, by their `remember` key — this window's session only.
 *
 * Not component state alone, because the thread is rebuilt under you: a new turn starting (an
 * agent's report now starts one) reloads the page into the thread, which mints new message ids
 * and mounts every message afresh. Held only in state, the report you were halfway through
 * snapped shut whenever the next one arrived.
 */
const opened = new Set<string>();

export function shouldFold(height: number): boolean {
  return height > FOLD_AFTER;
}

/**
 * How far to scroll the thread so a card that just opened or folded sits where it should.
 *
 * Where it was, normally — `before` is its top on screen when the button was pressed. Except a
 * long report read down to its end and folded from the button at the bottom: its top was far
 * above the screen, and keeping it there would leave you looking at whatever came after it. That
 * one comes back into view instead.
 */
export function scrollShift({
  before,
  now,
  floor,
  opened,
}: {
  /** The card's top on screen when the button was pressed. */
  before: number;
  /** Its top now, after the change and after the thread's own scrolling. */
  now: number;
  /** The thread's top on screen. */
  floor: number;
  opened: boolean;
}): number {
  const want = !opened && before < floor ? floor + MARGIN : before;
  return now - want;
}

export const Folded: FC<{
  children: ReactNode;
  /** What the button says while folded — "Show full report". */
  more?: string;
  /** Names this message across a rebuild of the thread, so opening it stays opened. */
  remember?: string;
  className?: string;
}> = ({ children, more = "Show all", remember, className }) => {
  const card = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const pressedAt = useRef<number | null>(null);
  const [tall, setTall] = useState(false);
  const [open, setOpen] = useState(() => (remember ? opened.has(remember) : false));
  const id = useId();

  // Measured, not counted in characters: a table or a code block is tall for its length, and a
  // paragraph is short for it. The inner box is never clamped, so its height is the whole message
  // whether or not the outer one is folding it.
  useLayoutEffect(() => {
    const el = body.current;
    if (!el) return;
    const measure = () => setTall(shouldFold(el.scrollHeight));
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(el);
    return () => observer?.disconnect();
  }, []);

  useLayoutEffect(() => {
    const before = pressedAt.current;
    pressedAt.current = null;
    const el = card.current;
    if (before === null || !el) return;
    let stop: (() => void) | null = null;
    let gone = false;
    // A microtask, so it runs after the thread's own reaction to this change: that is a
    // MutationObserver, whose callback was queued when the button's label changed — before this
    // effect ran, so ahead of this in the queue. Correcting first would only be undone.
    queueMicrotask(() => {
      if (!gone) stop = settle(messageOf(el), before, open);
    });
    // A second press, or the message going away, retires this one's pending correction — left
    // running, it put the card back where the *previous* press wanted it.
    return () => {
      gone = true;
      stop?.();
    };
  }, [open]);

  const folded = tall && !open;
  return (
    <div ref={card} className={className}>
      <div
        id={id}
        style={
          folded
            ? {
                maxHeight: FOLDED_HEIGHT,
                overflow: "hidden",
                // `overflow` clips only what this box contains *as a containing block*. Without a
                // position, an absolute child — the `sr-only` "Copy" label on every code block in
                // a report — is placed against the thread viewport instead, escapes the clip at
                // its unfolded position, and stretches the thread's scroll range by the hidden
                // length of the report. Scrolled to the end, the composer then rode up mid-window
                // over a blank band (2,032px of it on a 2026-12-19 review chat).
                position: "relative",
                // Dissolves rather than cuts, so it reads as more below and not as a clipped box.
                maskImage: "linear-gradient(to bottom, #000 calc(100% - 3rem), transparent)",
                WebkitMaskImage: "linear-gradient(to bottom, #000 calc(100% - 3rem), transparent)",
              }
            : undefined
        }
      >
        <div ref={body}>{children}</div>
      </div>
      {tall ? (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => {
            pressedAt.current = card.current
              ? messageOf(card.current).getBoundingClientRect().top
              : null;
            const next = !open;
            if (remember) {
              if (next) opened.add(remember);
              else opened.delete(remember);
            }
            setOpen(next);
          }}
          className="text-muted-foreground hover:text-foreground focus-visible:text-foreground mt-1 inline-flex cursor-pointer items-center gap-1 rounded text-ui-xs font-medium focus-visible:outline-none focus-visible:underline"
        >
          {open ? "Show less" : more}
          {open ? (
            <ChevronUp className="size-3" aria-hidden />
          ) : (
            <ChevronDown className="size-3" aria-hidden />
          )}
        </button>
      ) : null}
    </div>
  );
};

/** The whole message this sits in — its sender label included, which is what should come back
 *  into view — rather than only the folded text under it. */
function messageOf(el: HTMLElement): HTMLElement {
  return el.closest<HTMLElement>("[data-message-id]") ?? el;
}

/** Puts `card` where it belongs now and once more after the next layout; returns a cancel. */
function settle(card: HTMLElement, before: number, opened: boolean): () => void {
  const thread = card.closest<HTMLElement>('[data-slot="aui_thread-viewport"]');
  if (!thread) return () => {};
  const floor = thread.getBoundingClientRect().top;
  const place = () => {
    const shift = scrollShift({
      before,
      now: card.getBoundingClientRect().top,
      floor,
      opened,
    });
    // Instant, not `scrollTop +=`: the thread is `scroll-smooth`, so an assignment would glide
    // back from wherever the follow-to-bottom put it, and you would watch the jump it hides.
    if (Math.abs(shift) >= 1) thread.scrollBy({ top: shift, behavior: "instant" });
  };
  place();
  // And once more after the next layout. Messages are `content-visibility: auto`, so rows that
  // had never been on screen take their real height only as a long scroll brings them in, and
  // the card moves by the difference.
  const frame = requestAnimationFrame(place);
  return () => cancelAnimationFrame(frame);
}
