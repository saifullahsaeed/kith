import { afterEach, describe, expect, it, vi } from "vitest";

import { hasClosed, isShell, typist } from "./terminals";

afterEach(() => vi.unstubAllGlobals());

const answered = (status = 200) =>
  ({ ok: status < 400, status, json: () => Promise.resolve(status < 400 ? { ok: true } : { error: "gone" }) }) as Response;

describe("typing", () => {
  it("sends keys in order, one request at a time, and what was pressed meanwhile together", async () => {
    const sent: string[] = [];
    const answers: (() => void)[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => {
        sent.push((JSON.parse(String(init.body)) as { data: string }).data);
        return new Promise<Response>((resolve) => answers.push(() => resolve(answered())));
      }),
    );
    const type = typist("t1", () => {});
    type("l");
    type("s");
    type("\r");
    expect(sent).toEqual(["l"]);
    answers[0]();
    await vi.waitFor(() => expect(sent).toEqual(["l", "s\r"]));
  });

  it("drops what was held when the terminal is gone, and says so", async () => {
    const lost = vi.fn();
    const fetch = vi.fn(() => Promise.resolve(answered(404)));
    vi.stubGlobal("fetch", fetch);
    const type = typist("t1", lost);
    type("a");
    type("b");
    await vi.waitFor(() => expect(lost).toHaveBeenCalledOnce());
    expect(fetch).toHaveBeenCalledOnce();
  });
});

describe("what can be run", () => {
  it("is a block that says it is for a shell, and nothing guessed", () => {
    expect(["bash", "sh", "ZSH", "console"].every(isShell)).toBe(true);
    expect(["", undefined, "text", "python", "json"].some(isShell)).toBe(false);
  });

  it("is a block that has all arrived", () => {
    // `rm -rf /tmp/x` on its way in passes through `rm -rf /`.
    expect(hasClosed("rm -rf /", "Now:\n```bash\nrm -rf /")).toBe(false);
    expect(hasClosed("rm -rf /", "Now:\n```bash\nrm -rf /tmp/x\n```")).toBe(false);
    expect(hasClosed("cd app\n", "```bash\ncd app\nmake")).toBe(false);
    expect(hasClosed("cd app\nmake\n", "```bash\ncd app\nmake\n```\nDone")).toBe(true);
    expect(hasClosed("", "```bash\n")).toBe(false);
  });
});
