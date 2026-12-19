import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/**
 * The browser's one sound switch. Tabs themselves need a real `WebContentsView` and are not held
 * here; what is: the switch starts off, says what it was set to, and is still set after a restart
 * — the "stays as you leave it" the Settings row promises.
 */
let profile = "";

vi.mock("electron", () => ({
  app: { getPath: () => profile },
  BrowserWindow: class {},
  WebContentsView: class {},
  dialog: {},
  session: {},
  ipcMain: { handle: vi.fn(), on: vi.fn() },
}));

beforeEach(() => {
  profile = mkdtempSync(join(tmpdir(), "kith-sound-"));
  vi.resetModules();
});

afterEach(() => {
  rmSync(profile, { recursive: true, force: true });
});

describe("the browser's sound", () => {
  it("is on until someone mutes it", async () => {
    const views = await import("./web-views.js");
    expect(views.isBrowserMuted()).toBe(false);
  });

  it("says what it was set to, and keeps it across a restart", async () => {
    const views = await import("./web-views.js");
    expect(views.setBrowserMuted(true)).toBe(true);
    expect(JSON.parse(readFileSync(join(profile, "browser-sound.json"), "utf8"))).toEqual({ muted: true });

    vi.resetModules();
    const afterRestart = await import("./web-views.js");
    expect(afterRestart.isBrowserMuted()).toBe(true);

    expect(afterRestart.setBrowserMuted(false)).toBe(false);
    vi.resetModules();
    expect((await import("./web-views.js")).isBrowserMuted()).toBe(false);
  });

  it("treats a damaged file as sound on, not as an error", async () => {
    writeFileSync(join(profile, "browser-sound.json"), "{not json");
    const views = await import("./web-views.js");
    expect(views.isBrowserMuted()).toBe(false);
  });

  it("is a verb on the pane's channel, for both reading and setting", async () => {
    const { ipcMain } = await import("electron");
    const channel = await import("./web-view-channel.js");
    channel.installWebViewChannel();
    const handler = vi.mocked(ipcMain.handle).mock.calls.at(-1)?.[1] as (event: unknown, raw: unknown) => Promise<unknown>;

    expect(await handler({}, { verb: "sound" })).toEqual({ muted: false });
    expect(await handler({}, { verb: "mute", muted: true })).toEqual({ muted: true });
    expect(await handler({}, { verb: "sound" })).toEqual({ muted: true });
    // Anything but a literal true unmutes: a missing or garbled value must not leave it stuck.
    expect(await handler({}, { verb: "mute", muted: "yes" })).toEqual({ muted: false });
  });
});
