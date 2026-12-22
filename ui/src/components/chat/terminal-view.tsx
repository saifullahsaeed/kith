/**
 * One terminal, drawn.
 *
 * Its past comes from the server and is played into a fresh screen each time this mounts, so
 * leaving the tab and coming back finds it as it was. Then it follows: each read waits in the
 * server for something new, which is what makes a keystroke's echo immediate without a stream
 * held open.
 *
 * The past is played at the size it was printed for and only then fitted to the column: a shell
 * pads its prompt out to the last column, which at any other width leaves a stray line behind.
 *
 * **The past is played with the keyboard off.** Shells ask a terminal questions — what are you, what
 * colour is your background — and it answers by typing. Replaying an hour-old question would type
 * the answer again, into whatever is at the prompt now.
 */
import "@xterm/xterm/css/xterm.css";

import { useEffect, useImperativeHandle, useRef, type Ref } from "react";
import { FitAddon } from "@xterm/addon-fit";
import { WebLinksAddon } from "@xterm/addon-web-links";
import { Terminal, type ITheme } from "@xterm/xterm";

import { drawnAt, readOutput, sizeOf, typist, type Session } from "@/lib/terminals";
import { usePaneShowing } from "@/lib/pane-showing";
import { useDarkMode } from "@/lib/theme";
import { queryClient } from "@/lib/query";
import { keys } from "@/lib/query-keys";

export interface TerminalHandle {
  /** What is selected, or what is on screen when nothing is. */
  text: () => string;
}

export function TerminalView({ session, handle }: { session: Session; handle?: Ref<TerminalHandle> }) {
  const box = useRef<HTMLDivElement | null>(null);
  const screen = useRef<Terminal | null>(null);
  const dark = useDarkMode();
  const showing = usePaneShowing();
  const reading = useRef({ open: showing, wake: () => {}, cut: () => {} });
  const { id, conversation } = session;
  const typeable = session.kind === "terminal";

  useImperativeHandle(handle, () => ({ text: () => (screen.current ? textOf(screen.current) : "") }), []);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const term = new Terminal({
      fontFamily: getComputedStyle(document.documentElement).getPropertyValue("--font-mono") || "monospace",
      fontSize: 12,
      lineHeight: 1.25,
      theme: themeFrom(element),
      scrollback: 10_000,
      cursorBlink: typeable,
      disableStdin: !typeable,
      // A log has bare newlines, where a terminal's own output always returns the carriage.
      convertEol: !typeable,
      ...(typeable ? {} : { cursorInactiveStyle: "none" as const }),
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.loadAddon(new WebLinksAddon((_event, uri) => window.open(uri, "_blank", "noreferrer")));
    term.open(element);
    screen.current = term;

    const over = new AbortController();
    const gone = () => void queryClient.invalidateQueries({ queryKey: keys.terminals(conversation) });

    let settling: ReturnType<typeof setTimeout> | undefined;
    const say = () => {
      const size = { cols: term.cols, rows: term.rows };
      drawnAt(size);
      if (typeable) void sizeOf(id, size).catch(() => {});
    };
    let following = false;
    const refit = () => {
      if (!following || !element.clientWidth || !element.clientHeight) return;
      fit.fit();
      clearTimeout(settling);
      // Once the drag has stopped: a shell redraws its prompt for every size it is told.
      settling = setTimeout(say, 120);
    };
    const watcher = new ResizeObserver(refit);
    watcher.observe(element);

    const type = typist(id, gone);
    term.onData((data) => {
      if (following && typeable) type(data);
    });

    const follow = async () => {
      let at = 0;
      while (!over.signal.aborted) {
        if (!reading.current.open) {
          await new Promise<void>((resolve) => (reading.current.wake = resolve));
          continue;
        }
        const cut = new AbortController();
        reading.current.cut = () => cut.abort();
        let read;
        try {
          read = await readOutput(id, at, following, AbortSignal.any([over.signal, cut.signal]));
        } catch {
          if (over.signal.aborted) return;
          // Nothing is lost by it: the next read asks from the same place.
          if (cut.signal.aborted) continue;
          // The server is restarting, or the machine just woke. It answers again or it does not.
          await new Promise((resolve) => setTimeout(resolve, 1_000));
          continue;
        }
        if (over.signal.aborted) return;
        if (!read) return gone();
        at = read.to;
        const { bytes } = read;
        if (!following && read.cols) term.resize(read.cols, read.rows);
        // Drawn before the next is asked for, so a flood is read at the speed it can be shown.
        if (bytes.length) await new Promise<void>((resolve) => term.write(bytes, resolve));
        if (over.signal.aborted) return;
        if (!following && !read.more) {
          following = true;
          if (element.clientWidth && element.clientHeight) fit.fit();
          say();
        }
        if (read.ended) {
          term.options.disableStdin = true;
          term.options.cursorBlink = false;
          return;
        }
      }
    };
    void follow();
    if (typeable) term.focus();

    return () => {
      over.abort();
      clearTimeout(settling);
      watcher.disconnect();
      screen.current = null;
      term.dispose();
    };
  }, [id, conversation, typeable]);

  /* A chat you have switched away from is still mounted, and a read held open for it is one of the
   * window's six connections. It catches up when you come back. */
  useEffect(() => {
    reading.current.open = showing;
    if (showing) reading.current.wake();
    else reading.current.cut();
  }, [showing]);

  useEffect(() => {
    if (screen.current && box.current) screen.current.options.theme = themeFrom(box.current);
  }, [dark]);

  /* Keys pressed here are the terminal's. Escape would otherwise put a full-width column back, or
   * stop his turn, while it was meant for an editor. ⌘ combinations are the app's still. */
  useEffect(() => {
    const element = box.current;
    const keep = (event: KeyboardEvent) => {
      if (!event.metaKey) event.stopPropagation();
    };
    element?.addEventListener("keydown", keep);
    return () => element?.removeEventListener("keydown", keep);
  }, []);

  return <div ref={box} data-slot="terminal" className="h-full min-h-0 w-full overflow-hidden py-2 ps-3.5 pe-1" />;
}

function textOf(term: Terminal): string {
  const chosen = term.getSelection().trim();
  if (chosen) return chosen;
  const lines: string[] = [];
  const buffer = term.buffer.active;
  for (let row = buffer.viewportY; row < buffer.viewportY + term.rows; row += 1) {
    const line = buffer.getLine(row);
    if (!line) continue;
    // A line the window was too narrow for is one line still.
    if (line.isWrapped && lines.length) lines[lines.length - 1] += line.translateToString(true);
    else lines.push(line.translateToString(true));
  }
  return lines.join("\n").trim();
}

/* ── colours ───────────────────────────────────────────────────────────── */

/** The sixteen, tuned to sit on Kith's greys: the same hues in both themes, dark enough to read on
 *  white in one and light enough to read on near-black in the other. */
const DARK: ITheme = {
  black: "#3b3d42",
  red: "#e5736b",
  green: "#7fbf8a",
  yellow: "#d9b169",
  blue: "#7aa7e8",
  magenta: "#c08fd9",
  cyan: "#6fbcc4",
  white: "#c9cbd0",
  brightBlack: "#7b7e86",
  brightRed: "#f08f88",
  brightGreen: "#9bd3a4",
  brightYellow: "#e8c78a",
  brightBlue: "#9abef2",
  brightMagenta: "#d3abe6",
  brightCyan: "#92d2d9",
  brightWhite: "#f2f3f5",
};
const LIGHT: ITheme = {
  black: "#2b2d31",
  red: "#b3372f",
  green: "#2e7a40",
  yellow: "#8a6100",
  blue: "#2459b0",
  magenta: "#85409f",
  cyan: "#14717b",
  white: "#6a6d75",
  brightBlack: "#7b7e86",
  brightRed: "#c94a41",
  brightGreen: "#3a8f4e",
  brightYellow: "#9c7010",
  brightBlue: "#3a6fc7",
  brightMagenta: "#9a55b4",
  brightCyan: "#1f8590",
  brightWhite: "#3c3f45",
};

/** The palette, on the ground the column already has. */
function themeFrom(element: HTMLElement): ITheme {
  const root = getComputedStyle(document.documentElement);
  const ink = hex(root.getPropertyValue("--foreground"), "#dddddd");
  const ground = hex(groundOf(element), "#141416");
  const dark = document.documentElement.classList.contains("dark");
  return {
    ...(dark ? DARK : LIGHT),
    background: ground,
    foreground: ink,
    cursor: ink,
    cursorAccent: ground,
    selectionBackground: dark ? "#ffffff2e" : "#00000024",
  };
}

function groundOf(element: HTMLElement): string {
  for (let one: HTMLElement | null = element; one; one = one.parentElement) {
    const colour = getComputedStyle(one).backgroundColor;
    if (colour && colour !== "transparent" && !/(,|\/)\s*0\)$/.test(colour)) return colour;
  }
  return "";
}

/** Any CSS colour as the hex xterm reads. The tokens are `oklch`, which it does not parse. */
function hex(colour: string, otherwise: string): string {
  const pen = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  if (!pen || !colour.trim()) return otherwise;
  pen.canvas.width = pen.canvas.height = 1;
  pen.fillStyle = colour.trim();
  pen.fillRect(0, 0, 1, 1);
  const [red, green, blue, alpha] = pen.getImageData(0, 0, 1, 1).data;
  if (!alpha) return otherwise;
  return `#${[red, green, blue].map((one) => one.toString(16).padStart(2, "0")).join("")}`;
}
