/**
 * Cmd+W closes the tab in front of you, and the window once there is no tab left to close.
 *
 * It closed the window outright. The File menu's standard role owns Cmd+W as Close Window, and
 * a menu accelerator is dispatched here in the main process — a renderer `keydown` cannot see it
 * or cancel it — so the layout's own keyboard (`ui/src/components/shell/layout/keys.ts`) could
 * never take the key, and a person reaching for "close this tab" hid all of Kith instead.
 *
 * So the menu item is ours, and it asks the page. Only the page knows which tab is in front;
 * only this process can close the window. The page answers by closing a tab, or by sending
 * `NOTHING_TO_CLOSE` back — which the preload also sends on its behalf when no layout has said
 * it is listening, so a page still loading, or the splash, never swallows the key.
 *
 * Close Window keeps its own item on Shift+Cmd+W, where VS Code has it. Closing the window
 * still only hides it (see `window.ts`): Kith keeps running in the menu bar, as before.
 */

import { BrowserWindow, ipcMain, type BaseWindow, type MenuItemConstructorOptions } from "electron";

import { BACKEND_ORIGIN } from "../config";

import { getMainWindow } from "./window";

/** Main → page: close the tab in front. Mirrored in `preload.ts`. */
export const CLOSE_TAB = "kith:close-tab";
/** Page → main: there was no tab to close, so close the window. Mirrored in `preload.ts`. */
export const NOTHING_TO_CLOSE = "kith:nothing-to-close";

/** What Cmd+W does to the window it was pressed in. Pure, so the three cases are tested. */
export function closeTarget(window: { isMain: boolean; url: string }): "page" | "window" {
  // A sign-in popup, or any other window that is not Kith's own: it is the thing to close.
  if (!window.isMain) return "window";
  // Kith's window showing something that is not Kith — Chromium's error page after a failed
  // load has no preload, so nobody would answer. Closing is the only thing Cmd+W can mean.
  return sameOrigin(window.url, BACKEND_ORIGIN) ? "page" : "window";
}

function sameOrigin(url: string, origin: string): boolean {
  try {
    return new URL(url).origin === new URL(origin).origin;
  } catch {
    return false;
  }
}

function closeTabOrWindow(target: BaseWindow | undefined): void {
  if (!target || target.isDestroyed()) return;
  const main = getMainWindow();
  const isMain = !!main && target === main;
  const url = target instanceof BrowserWindow ? target.webContents.getURL() : "";
  if (closeTarget({ isMain, url }) === "page" && main) main.webContents.send(CLOSE_TAB);
  else target.close();
}

/** The File menu: Close Tab on Cmd+W, Close Window on Shift+Cmd+W. */
export function fileMenu(): MenuItemConstructorOptions {
  const isMac = process.platform === "darwin";
  return {
    label: "File",
    submenu: [
      { label: "Close Tab", accelerator: "CmdOrCtrl+W", click: (_item, window) => closeTabOrWindow(window) },
      { role: "close", label: "Close Window", accelerator: "Shift+CmdOrCtrl+W" },
      ...(isMac ? [] : [{ type: "separator" as const }, { role: "quit" as const }]),
    ],
  };
}

/** The page's answer. Only Kith's own window may ask for itself to be closed. */
export function installCloseTab(): void {
  ipcMain.on(NOTHING_TO_CLOSE, (event) => {
    const main = getMainWindow();
    if (main && !main.isDestroyed() && event.sender === main.webContents) main.close();
  });
}
