import { describe, expect, it } from "vitest";

import type { BrainSnapshot, TimelineEvent } from "@/lib/backend/brain";
import { activityStrip, breakdown, buildDays, chipTotals, foldDay, joinPages, toLifeEvents } from "./lifetime-fold";
import type { LifeEvent } from "./lifetime-fold";

/** A local time on 30 September 2026, so day boundaries are the reader's own. */
const at = (hour: number, minute = 0, day = 30) => new Date(2026, 8, day, hour, minute).getTime();

let seq = 0;
const ev = (kind: LifeEvent["kind"], ms: number, extra: Partial<LifeEvent> = {}): LifeEvent => ({
  key: `${kind}:${++seq}`,
  kind,
  ms,
  text: `${kind} ${seq}`,
  project: "",
  ...extra,
});

describe("foldDay", () => {
  it("folds back-to-back events of one kind on one project, and only those", () => {
    const rows = foldDay([
      ev("memory", at(16, 1), { project: "Harrier" }),
      ev("memory", at(16, 0), { project: "Harrier" }),
      ev("memory", at(15, 59), { project: "Localis" }),
      ev("reminder", at(15, 41), { project: "Localis" }),
      ev("memory", at(15, 30), { project: "Localis" }),
    ]);
    expect(rows.map((row) => [row.kind, row.project, row.events.length])).toEqual([
      ["memory", "Harrier", 2],
      ["memory", "Localis", 1],
      ["reminder", "Localis", 1],
      ["memory", "Localis", 1],
    ]);
  });

  it("keys a run by its oldest event, so the key survives the run growing", () => {
    const older = ev("memory", at(9));
    const before = foldDay([ev("memory", at(10)), older]);
    const after = foldDay([ev("memory", at(11)), ev("memory", at(10)), older]);
    expect(after[0]!.key).toBe(before[0]!.key);
  });
});

describe("buildDays", () => {
  it("never folds across midnight, and counts a day before folding", () => {
    const days = buildDays([
      ev("memory", at(0, 5, 30)),
      ev("memory", at(23, 55, 29)),
      ev("memory", at(23, 50, 29)),
    ]);
    expect(days.map((day) => [day.key, day.count, day.bursts.length])).toEqual([
      ["2026-09-30", 1, 1],
      ["2026-09-29", 2, 1],
    ]);
  });

  it("sorts newest first whatever order the events arrive in", () => {
    const days = buildDays([ev("memory", at(9, 0, 28)), ev("memory", at(9, 0, 30)), ev("memory", at(9, 0, 29))]);
    expect(days.map((day) => day.key)).toEqual(["2026-09-30", "2026-09-29", "2026-09-28"]);
  });
});

describe("toLifeEvents", () => {
  const snap = {
    projects: [
      { id: 31, name: "Harrier", status: "active" },
      { id: 33, name: "AI personal finance — mobile design", status: "active" },
      { id: 35, name: "Ironline Haulage — operations portal", status: "active" },
    ],
    messages: [
      { id: 1261, kind: "delivered", link: "/tasks/223", body: "", read: 1, sender: "kith", created_at: "" },
      { id: 1260, kind: "asked", link: "/chat/abc", project_id: 31, body: "", read: 1, sender: "kith", created_at: "" },
      { id: 1200, kind: "note", link: null, body: "", read: 1, sender: "kith", created_at: "" },
    ],
  } as unknown as Pick<BrainSnapshot, "projects" | "messages">;

  const timeline: TimelineEvent[] = [
    { kind: "message", at: "2026-09-30T15:38:43Z", text: "Finished something on “CLI and container a team can run”: PR Review Report UI Design", meta: { id: 1261 } },
    { kind: "message", at: "2026-09-30T15:23:56Z", text: "I need an answer before I can carry on: Where would you like to publish this?", meta: { id: 1260 } },
    { kind: "message", at: "2026-09-30T15:00:00Z", text: "A note for you", meta: { id: 1200 } },
    { kind: "message", at: "2026-09-30T14:00:00Z", text: "Finished something on “The complete Pace mobile screen set”: 54 · Form error", meta: { id: 999 } },
    // What an older server sent for a board task; the kind is gone from the client's types.
    { kind: "task" as never, at: "2026-09-30T11:25:40Z", text: "A notification can be raised by any app", meta: { id: 265, status: "working" } },
    { kind: "memory", at: "2026-09-30T09:17:51Z", text: "Ironline Haulage (#35) sign-in direction, settled", meta: { id: 114, level: "recall" } },
  ];

  const events = toLifeEvents(timeline, snap);

  it("leaves out an old output alert and an old board task, which went with the project board", () => {
    expect(events.some((e) => e.text.includes("PR Review Report"))).toBe(false);
    expect(events.some((e) => e.text.includes("Form error"))).toBe(false);
    expect(events.some((e) => e.text.includes("A notification can be raised"))).toBe(false);
    expect(events.map((e) => e.kind)).toEqual(["asked", "memory"]);
  });

  it("keeps his questions, with their chat, and drops notes", () => {
    expect(events.find((e) => e.kind === "asked")).toMatchObject({ text: "Where would you like to publish this?", link: "/chat/abc", project: "Harrier" });
    expect(events.some((e) => e.text === "A note for you")).toBe(false);
  });

  it("gives a memory the project it names", () => {
    expect(events.find((e) => e.kind === "memory")).toMatchObject({ project: "Ironline Haulage — operations portal", projectId: 35 });
  });
});

describe("pages", () => {
  const snap = { projects: [{ id: 33, name: "Pace", status: "active" }], messages: [] } as unknown as Pick<
    BrainSnapshot,
    "projects" | "messages"
  >;
  /** A memory, `minute` minutes past noon on 30 September, local. */
  const memory = (id: number, minute: number): TimelineEvent => ({
    kind: "memory",
    at: new Date(at(12, minute)).toISOString(),
    text: `thing ${id}`,
    meta: { id, level: "recall" },
  });
  // A run of six memories, and a page edge after the fourth — where the 500th event fell.
  const newer = { events: [memory(6, 50), memory(5, 40), memory(4, 30), memory(3, 20)] };
  const older = { events: [memory(2, 10), memory(1, 0), { kind: "reminder", at: new Date(at(9)).toISOString(), text: "Morning", meta: { id: 1 } } as TimelineEvent] };

  it("folds a run split by a page edge into one row once both pages are loaded", () => {
    const first = buildDays(toLifeEvents(joinPages([newer]), snap));
    expect(first[0]!.bursts.map((burst) => [burst.kind, burst.events.length])).toEqual([["memory", 4]]);

    const both = buildDays(toLifeEvents(joinPages([newer, older]), snap));
    expect(both[0]!.bursts.map((burst) => [burst.kind, burst.events.length])).toEqual([
      ["memory", 6],
      ["reminder", 1],
    ]);
    expect(both[0]!.bursts[0]!.events.map((e) => e.text)).toEqual(["thing 6", "thing 5", "thing 4", "thing 3", "thing 2", "thing 1"]);
  });

  it("draws an event once even when two pages both hold it", () => {
    const overlapping = { events: [memory(3, 20), ...older.events] };
    expect(joinPages([newer, overlapping]).filter((event) => event.meta.id === 3)).toHaveLength(1);
  });

  it("knows a question from a note without the snapshot, which holds only the newest messages", () => {
    const [asked] = toLifeEvents(
      [{ kind: "message", at: "2026-08-02T10:00:00Z", text: "Which font?", meta: { id: 5, kind: "asked", link: "/chat/x", projectId: 33 } }],
      snap,
    );
    expect(asked).toMatchObject({ kind: "asked", link: "/chat/x", project: "Pace" });
  });

  it("counts the chips over all of history from the server's totals", () => {
    const totals = chipTotals({
      totals: { memory: 90, reminder: 24, message: 254 },
      message_kinds: { delivered: 101, asked: 68, stuck: 8, note: 74, reachout: 3 },
    });
    // Notes, reach-outs and old output alerts are not on this screen, so "All" does not count them.
    expect(totals).toEqual({ all: 90 + 24 + 68 + 8, memory: 90, reminders: 24 });
    // A server from before paging sends no totals, and the screen counts what it has.
    expect(chipTotals({ totals: null, message_kinds: null })).toBeNull();
  });
});

describe("activityStrip", () => {
  it("is thirty local days ending today, with counts by kind", () => {
    const now = at(15);
    const strip = activityStrip([ev("reminder", at(9)), ev("asked", at(10)), ev("asked", at(11)), ev("memory", at(9, 0, 1)), ev("memory", at(9, 0, 30 - 30))], now);
    expect(strip).toHaveLength(30);
    expect(strip[29]!.key).toBe("2026-09-30");
    expect(strip[0]!.key).toBe("2026-09-01");
    expect(strip[29]!.count).toBe(3);
    expect(strip[29]!.kinds).toEqual({ reminder: 1, asked: 2 });
    expect(strip[0]!.count).toBe(1);
    // 31 August is outside the window and counted nowhere.
    expect(strip.reduce((sum, day) => sum + day.count, 0)).toBe(4);
  });
});

describe("phrases", () => {
  it("says a day's mix the way the tooltip does", () => {
    expect(breakdown({ memory: 4, reminder: 4 })).toBe("4 memories · 4 reminders");
    expect(breakdown({ memory: 1, asked: 2 })).toBe("1 memory · 2 questions");
  });
});
