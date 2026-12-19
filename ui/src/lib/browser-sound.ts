/**
 * The built-in browser's one sound switch: every tab in every conversation, muted or not.
 *
 * The truth lives in the desktop main process (`web-views.ts`, `setBrowserMuted`), which makes the
 * pages and keeps the switch across restarts. This is the window's copy of it: asked for once,
 * then kept current from the status the shell pushes for any browser — so the pane's button and
 * the Settings switch agree without either asking the other. `null` outside the desktop shell,
 * where there is no browser to silence and nothing should offer to.
 */
import { useSyncExternalStore } from "react";

interface Bridge {
  ask(request: Record<string, unknown>): Promise<Record<string, unknown>>;
  onStatus(listener: (status: Record<string, unknown>) => void): () => void;
}

function bridge(): Bridge | undefined {
  return (window as unknown as { kith?: { webView?: Bridge } }).kith?.webView;
}

let muted: boolean | null = null;
let started = false;
const listeners = new Set<() => void>();

function set(value: unknown): void {
  if (typeof value !== "boolean" || value === muted) return;
  muted = value;
  for (const listener of listeners) listener();
}

function start(): void {
  const shell = bridge();
  if (started || !shell) return;
  started = true;
  shell.onStatus((status) => set(status.muted));
  void shell.ask({ verb: "sound" }).then((answer) => set(answer?.muted));
}

function subscribe(listener: () => void): () => void {
  start();
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Muted, unmuted, or `null` while unknown or outside the desktop shell. */
export function useBrowserMuted(): boolean | null {
  return useSyncExternalStore(subscribe, () => muted, () => null);
}

/** Flip the switch for the whole browser. Resolves to what the shell says is now in force. */
export async function setBrowserMuted(value: boolean): Promise<boolean | null> {
  const shell = bridge();
  if (!shell) return null;
  const answer = await shell.ask({ verb: "mute", muted: value });
  set(answer?.muted);
  return muted;
}

/** For tests: forget what was learned, as a fresh window would. */
export function forgetBrowserSound(): void {
  muted = null;
  started = false;
  listeners.clear();
}
