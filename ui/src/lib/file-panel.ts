/**
 * Files open beside a chat: which ones, which is in front, and how a click anywhere in the chat
 * gets a file there.
 *
 * A file you click used to open in a window-sized dialog over everything, which hid the chat it
 * was mentioned in and every other file you had just looked at. Now the chat's own column has a
 * Files tab that holds the folder *and* the files open from it — a strip of open files over a
 * viewer, the way an editor's side panel works — and every file link inside the chat lands there.
 *
 * **Routed by where the click happened, not by which chat is focused.** Each chat tab provides a
 * `FileHost` around its thread and its column, so a path in a reply, a tool card, a diff or a
 * markdown file already open in the column opens in *that* tab's column — including with two chats
 * side by side, where "the focused one" would be a guess. Outside any chat (the Control Panel, a
 * dialog over the window) there is no column to open into, and `useOpenFile` falls back to the
 * dialog, because a column opening behind a takeover would read as a click that did nothing.
 *
 * **Keyed by the host tab, held in a store.** The column mounts only the tab on screen, so the
 * open files have to outlive the Files panel unmounting when you switch to Activity and back.
 */
import { createContext, useContext } from "react";
import { create } from "zustand";

import { toSandboxPath, useFileViewer } from "@/lib/files";

/** One open file. `path` is what was asked for; `resolved` is where the server found it, which
 *  differs when he wrote a bare name (`report.md`) for a file in a subfolder. */
export type OpenFile = { path: string; resolved?: string };

export type FileStack = {
  files: OpenFile[];
  /** The open file in front, by its `path`; null shows the folder. */
  active: string | null;
  /** Bumped on every request to show a file, so the column switches to Files even when the
   *  file asked for is already the one in front. */
  asked: number;
};

const EMPTY: FileStack = { files: [], active: null, asked: 0 };

/** The most files a column keeps open. Opening one more closes the oldest that is not in front,
 *  so following links through a reply cannot grow a strip nobody can read. */
export const MAX_OPEN = 12;

/** Absolute paths and home-relative ones are the same file whoever asks; a relative one is
 *  compared as written. Trailing slashes and `./` never make two tabs of one file. */
function same(a: OpenFile, path: string): boolean {
  const clean = (one: string) => one.trim().replace(/^\.\//, "").replace(/\/+$/, "");
  const want = clean(path);
  return clean(a.path) === want || (a.resolved != null && clean(a.resolved) === want);
}

type FilePanelState = {
  hosts: Record<string, FileStack>;
  /** Open `path` in `host`'s column and put it in front. An already-open file is brought forward
   *  rather than opened twice. */
  open: (host: string, path: string) => void;
  /** Put an open file in front, or the folder (`null`). */
  show: (host: string, path: string | null) => void;
  close: (host: string, path: string) => void;
  /** Close every file in the column. */
  closeAll: (host: string) => void;
  /** The server found `path` at `resolved`. If that file is already open under another name the
   *  two tabs become one; otherwise this tab learns where its file is. */
  resolve: (host: string, path: string, resolved: string) => void;
  /** Swap one open file for another in the same place — picking one of several matches. */
  replace: (host: string, path: string, next: string) => void;
};

export const useFilePanel = create<FilePanelState>((set) => {
  const edit = (host: string, change: (stack: FileStack) => FileStack) =>
    set((state) => ({ hosts: { ...state.hosts, [host]: change(state.hosts[host] ?? EMPTY) } }));

  return {
    hosts: {},
    open: (host, raw) => {
      // The same spelling the dialog uses, so a path written `~/x` or `/home/kith/x` is the file
      // the server reads rather than a name it has to search for.
      const path = toSandboxPath(raw);
      if (!path) return;
      edit(host, (stack) => {
        const held = stack.files.find((one) => same(one, path));
        if (held) return { ...stack, active: held.path, asked: stack.asked + 1 };
        let files = [...stack.files, { path }];
        if (files.length > MAX_OPEN) {
          const drop = files.findIndex((one) => one.path !== stack.active);
          files = files.filter((_, index) => index !== drop);
        }
        return { files, active: path, asked: stack.asked + 1 };
      });
    },
    show: (host, path) => edit(host, (stack) => ({ ...stack, active: path })),
    close: (host, path) =>
      edit(host, (stack) => {
        const at = stack.files.findIndex((one) => one.path === path);
        if (at < 0) return stack;
        const files = stack.files.filter((_, index) => index !== at);
        // The neighbour takes its place, the way closing an editor tab does; the folder when it
        // was the last one.
        const active =
          stack.active !== path ? stack.active : (files[at]?.path ?? files[at - 1]?.path ?? null);
        return { ...stack, files, active };
      }),
    closeAll: (host) => edit(host, (stack) => ({ ...stack, files: [], active: null })),
    resolve: (host, path, resolved) =>
      edit(host, (stack) => {
        const twin = stack.files.find((one) => one.path !== path && same(one, resolved));
        if (twin) {
          const files = stack.files.filter((one) => one.path !== path);
          return { ...stack, files, active: stack.active === path ? twin.path : stack.active };
        }
        return {
          ...stack,
          files: stack.files.map((one) => (one.path === path ? { ...one, resolved } : one)),
        };
      }),
    replace: (host, path, next) =>
      edit(host, (stack) => {
        const twin = stack.files.find((one) => same(one, next));
        if (twin) {
          const files = stack.files.filter((one) => one.path !== path || one === twin);
          return { ...stack, files, active: twin.path };
        }
        return {
          ...stack,
          files: stack.files.map((one) => (one.path === path ? { path: next } : one)),
          active: stack.active === path ? next : stack.active,
        };
      }),
  };
});

/** A column's open files. A stable empty answer for a column that has none. */
export function useFileStack(host: string): FileStack {
  return useFilePanel((state) => state.hosts[host] ?? EMPTY);
}

/** The chat tab a component is drawn inside, and how to open a file in its column. */
export type FileHostValue = {
  /** The host tab's key — which column's files these are. */
  host: string;
  /** Open a file in this tab's column, attaching the Files panel if it is not there yet. */
  open: (path: string) => void;
};

export const FileHost = createContext<FileHostValue | null>(null);

/** The column this component's files open in, or null outside any chat. */
export function useFileHost(): FileHostValue | null {
  return useContext(FileHost);
}

/**
 * How to open a file from here: in this chat's column when there is one, the dialog otherwise.
 *
 * Every place that shows a path uses this rather than reaching for the dialog's store, so where
 * a file opens is decided in one place — by where the link is.
 */
export function useOpenFile(): (path: string) => void {
  const host = useContext(FileHost);
  const dialog = useFileViewer((state) => state.open);
  return host?.open ?? dialog;
}

/** One `FileHostValue` per chat tab, so the context a tab provides keeps its identity across
 *  renders and nothing under it re-renders because the shell did. */
const HOSTS = new Map<string, FileHostValue>();

/**
 * The file host for a chat tab: opening a file puts it in the tab's strip and makes sure the
 * Files panel is attached to the tab's column — `attachFiles` is the shell's, so this module
 * never has to know how a column is laid out.
 */
export function fileHostFor(host: string, attachFiles: () => void): FileHostValue {
  let held = HOSTS.get(host);
  if (!held) {
    held = {
      host,
      open: (path) => {
        useFilePanel.getState().open(host, path);
        attachFiles();
      },
    };
    HOSTS.set(host, held);
  }
  return held;
}

/** The chat in front of you, for an open that comes from no chat at all — the ⌘K palette. Set by
 *  the shell while a chat is in front and nothing covers it; null under a takeover, where a
 *  column opening behind the Control Panel would be a click that did nothing. */
let inFront: FileHostValue | null = null;

export function setFileHostInFront(host: FileHostValue | null): void {
  inFront = host;
}

/** Open a file from somewhere that is not inside a chat: in the column of the chat in front, or
 *  the dialog when no chat is in front. */
export function openFileInFront(path: string): void {
  if (inFront) inFront.open(path);
  else useFileViewer.getState().open(path);
}
