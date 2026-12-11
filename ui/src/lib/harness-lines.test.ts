import { describe, expect, it } from "vitest";

import { toThreadMessages } from "@/components/chat/to-thread-messages";
import { harnessSummary, isHarnessLine } from "@/lib/harness-lines";

const FINISHED =
  "Something you started in the background has finished. Check on it and tell them what changed — briefly, the way you would mid-conversation, not a report — or that nothing has, if that's the honest answer.\n\n- The background task `bg-test` ('sleep 5') finished. Its last output:\n```\ndone\n```";

describe("harness wake lines", () => {
  it("recognises the scheduler's openers and nothing a person would type", () => {
    expect(isHarnessLine(FINISHED)).toBe(true);
    expect(isHarnessLine("  One of your reminders just fired. Check on it…")).toBe(true);
    expect(isHarnessLine("Something you started earlier is broken")).toBe(false);
    expect(isHarnessLine("did the reminder fire?")).toBe(false);
  });

  it("keeps what happened and the notes, and drops the instruction to him", () => {
    const { headline, detail } = harnessSummary(FINISHED);
    expect(headline).toBe("bg-test finished");
    expect(detail.startsWith("- The background task `bg-test`")).toBe(true);
    expect(detail).not.toContain("Check on it");
    expect(harnessSummary("One of your reminders just fired. Check on it.").detail).toBe("");
  });

  it("names what fired: the reminder's words, the task and how it ended", () => {
    expect(
      harnessSummary("One of your reminders just fired. Check on it.\n\n- Check the **build** and report\n- (standing) Tidy notes").headline,
    ).toBe("Reminder: Check the build and report (+1 more)");
    expect(
      harnessSummary(
        "Something you started in the background has finished. Check on it.\n\n- The background task `pytest` (pytest -q) failed with exit code 1.",
      ).headline,
    ).toBe("pytest failed (exit 1)");
    expect(harnessSummary("One of your reminders just fired. Check on it.").headline).toBe("A reminder fired");
  });

  it("draws a stored wake that was recorded as the person's as the harness's", () => {
    const [woken, mine] = toThreadMessages([
      { role: "user", parts: [{ kind: "text", text: FINISHED }] },
      { role: "user", parts: [{ kind: "text", text: "ok go ahead" }] },
    ]);
    expect(woken?.role).toBe("system");
    expect(mine?.role).toBe("user");
  });
});
