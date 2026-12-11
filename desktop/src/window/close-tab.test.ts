import { describe, expect, it, vi } from "vitest";

vi.mock("electron", () => ({ BrowserWindow: class {}, ipcMain: { on: vi.fn() } }));
vi.mock("./window", () => ({ getMainWindow: () => null }));

import { BACKEND_ORIGIN } from "../config";

import { closeTarget, fileMenu } from "./close-tab";

/**
 * Cmd+W closed the whole window. The page decides which tab is in front, so the shell has to ask
 * it — but only when it is Kith's own page there to answer.
 */
describe("what Cmd+W closes", () => {
  it("asks Kith's own page, which closes the tab in front", () => {
    expect(closeTarget({ isMain: true, url: `${BACKEND_ORIGIN}/c/abc` })).toBe("page");
  });

  it("closes a window that is not Kith's — a sign-in popup", () => {
    expect(closeTarget({ isMain: false, url: `${BACKEND_ORIGIN}/` })).toBe("window");
  });

  it("closes Kith's window when it is showing something no page can answer for", () => {
    expect(closeTarget({ isMain: true, url: "chrome-error://chromewebdata/" })).toBe("window");
    expect(closeTarget({ isMain: true, url: "" })).toBe("window");
  });

  it("puts Close Tab on Cmd+W and Close Window on Shift+Cmd+W", () => {
    const items = fileMenu().submenu as { label?: string; accelerator?: string }[];
    const keys = Object.fromEntries(items.filter((one) => one.label).map((one) => [one.label, one.accelerator]));
    expect(keys).toEqual({ "Close Tab": "CmdOrCtrl+W", "Close Window": "Shift+CmdOrCtrl+W" });
  });
});
