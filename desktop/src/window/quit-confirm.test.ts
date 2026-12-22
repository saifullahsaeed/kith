import { beforeEach, describe, expect, it, vi } from "vitest";

const electron = vi.hoisted(() => ({
  app: { focus: vi.fn(), quit: vi.fn() },
  dialog: { showMessageBox: vi.fn() },
}));
vi.mock("electron", () => electron);
vi.mock("./window", () => ({ getMainWindow: () => null }));
vi.mock("../server/api-token", () => ({ apiHeaders: () => ({}) }));
vi.mock("../server/server-process", () => ({ ownsServer: () => true }));

import { quitQuestion, runningFrom } from "./quit-confirm";

const nothing = { chats: [], tasks: [], terminals: [] };
const chat = { title: "Whiteboard", working: true, agents: 0 };

describe("what counts as still running", () => {
  it("takes chats mid-turn, chats whose agents are busy, and live background tasks", () => {
    const found = runningFrom(
      [
        { title: "Whiteboard", working: true, agentsWorking: 2 },
        { title: "Waiting on its agent", working: false, agentsWorking: 1 },
        { title: "Finished", working: false, agentsWorking: 0 },
      ],
      [
        { name: "preview", alive: true },
        { name: "old-build", alive: false },
      ],
    );
    expect(found.chats.map((one) => one.title)).toEqual(["Whiteboard", "Waiting on its agent"]);
    expect(found.tasks).toEqual(["preview"]);
  });

  it("takes a terminal with something running in it, and not one at its prompt", () => {
    const found = runningFrom([], [], [
      { kind: "terminal", name: "Terminal", busy: true, command: "npm run dev" },
      { kind: "terminal", name: "Terminal 2", busy: false, command: "ls" },
      { kind: "process", name: "preview", busy: true, command: "vite" },
    ]);
    expect(found.terminals).toEqual(["npm run dev"]);
  });
});

describe("what it asks", () => {
  it("still asks when nothing is running, because the slip is the key and not the work", () => {
    const asked = quitQuestion(nothing, true);
    expect(asked.message).toBe("Quit Kith?");
    expect(asked.detail).toContain("Nothing is running");
  });

  it("names the work, and makes Cancel what Return does", () => {
    const asked = quitQuestion({ ...nothing, chats: [{ ...chat, agents: 2 }], tasks: ["preview"] }, true);
    expect(asked.message).toContain("still working");
    expect(asked.detail).toContain("Whiteboard (2 agents working)");
    expect(asked.detail).toContain("1 background task: preview");
    expect(asked.buttons?.[asked.defaultId ?? 0]).toBe("Cancel");
    expect(asked.buttons?.[asked.cancelId ?? 0]).toBe("Cancel");
  });

  it("says work stops only when the server goes with the app", () => {
    expect(quitQuestion({ ...nothing, chats: [chat] }, true).detail).toContain("Quitting stops Kith");
    expect(quitQuestion({ ...nothing, chats: [chat] }, false).detail).toContain("carries on after the app quits");
  });

  it("says a terminal ends with the app, unless the server stays", () => {
    const running = { ...nothing, terminals: ["npm run dev"] };
    expect(quitQuestion(running, true).detail).toContain("In a terminal: npm run dev");
    expect(quitQuestion(running, true).detail).toContain("ends with the app");
    expect(quitQuestion(running, false).detail).toContain("carries on after the app quits");
  });

  it("says background tasks outlive the app, which they do whoever owns the server", () => {
    const asked = quitQuestion({ ...nothing, tasks: ["preview"] }, true);
    expect(asked.message).toBe("Quit Kith?");
    expect(asked.detail).toContain("keep running after the app quits");
    expect(asked.detail).not.toContain("Quitting stops");
  });

  it("counts what it does not name", () => {
    const chats = Array.from({ length: 8 }, (_, at) => ({ ...chat, title: `Chat ${at}` }));
    expect(quitQuestion({ ...nothing, chats }, true).detail).toContain("3 more chats");
  });

  it("does not claim nothing is running when it could not find out", () => {
    expect(quitQuestion(null, true).detail).toContain("could not check");
  });
});

describe("the quit itself", () => {
  beforeEach(() => {
    vi.resetModules();
    electron.app.quit.mockReset();
    electron.dialog.showMessageBox.mockReset();
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({}) })));
  });

  it("is held until the answer is yes, then goes through", async () => {
    electron.dialog.showMessageBox.mockResolvedValue({ response: 0 });
    const { mayQuit } = await import("./quit-confirm.js");
    expect(mayQuit()).toBe(false);
    await vi.waitFor(() => expect(electron.app.quit).toHaveBeenCalledOnce());
    expect(mayQuit()).toBe(true);
  });

  it("is dropped on Cancel, and asks again next time", async () => {
    electron.dialog.showMessageBox.mockResolvedValue({ response: 1 });
    const { mayQuit } = await import("./quit-confirm.js");
    expect(mayQuit()).toBe(false);
    await vi.waitFor(() => expect(electron.dialog.showMessageBox).toHaveBeenCalledOnce());
    await new Promise((settled) => setTimeout(settled));
    expect(electron.app.quit).not.toHaveBeenCalled();
    expect(mayQuit()).toBe(false);
    await vi.waitFor(() => expect(electron.dialog.showMessageBox).toHaveBeenCalledTimes(2));
  });

  it("opens one question however many times Cmd+Q is pressed", async () => {
    electron.dialog.showMessageBox.mockReturnValue(new Promise(() => {}));
    const { mayQuit } = await import("./quit-confirm.js");
    mayQuit();
    mayQuit();
    await vi.waitFor(() => expect(electron.dialog.showMessageBox).toHaveBeenCalled());
    mayQuit();
    expect(electron.dialog.showMessageBox).toHaveBeenCalledOnce();
  });

  it("never holds up a shutdown", async () => {
    const { mayQuit, quitWithoutAsking } = await import("./quit-confirm.js");
    quitWithoutAsking();
    expect(mayQuit()).toBe(true);
    expect(electron.dialog.showMessageBox).not.toHaveBeenCalled();
  });
});
