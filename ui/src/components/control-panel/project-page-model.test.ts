import { describe, expect, it } from "vitest";

import type { ConversationSummary, StoredTurn } from "@/lib/backend/conversations";
import {
  filesWritten,
  filterChats,
  insideProject,
  looksLikeALink,
  plainText,
  rowWhen,
  shortDay,
  whatYouAsked,
} from "./project-page-model";

const NOW = new Date(2026, 9, 1, 15, 0); // 1 Oct 2026, 3 PM local

describe("shortDay / rowWhen", () => {
  it("names today and yesterday, and writes other days short", () => {
    expect(shortDay(new Date(2026, 9, 1, 9, 40).toISOString(), NOW)).toBe("Today");
    expect(shortDay(new Date(2026, 8, 30, 23, 0).toISOString(), NOW)).toBe("Yesterday");
    // Not "Tuesday": a weekday beside "Sep 18" in a column asks you to work out which came first.
    expect(shortDay(new Date(2026, 8, 22, 12, 0).toISOString(), NOW)).toBe("Sep 22");
    expect(shortDay(new Date(2025, 11, 3).toISOString(), NOW)).toBe("Dec 3, 2025");
    expect(shortDay("not a date", NOW)).toBe("");
  });

  it("puts the time on a row only when it was today", () => {
    expect(rowWhen(new Date(2026, 9, 1, 13, 9).toISOString(), NOW)).toBe("Today, 1:09 PM");
    expect(rowWhen(new Date(2026, 8, 23, 13, 9).toISOString(), NOW)).toBe("Sep 23");
  });
});

const chat = (over: Partial<ConversationSummary>): ConversationSummary => ({
  id: "c",
  title: "hey",
  sessionId: "s",
  createdAt: "2026-10-01T11:19:00Z",
  updatedAt: "2026-10-01T13:09:00Z",
  messages: 2,
  lastSaid: "",
  transcript: "",
  projectId: 16,
  working: false,
  waiting: false,
  parentId: null,
  agentName: "",
  agentState: "",
  agents: 0,
  agentsWorking: 0,
  ...over,
});

describe("filterChats", () => {
  const items = [
    chat({ id: "a", title: "hey", working: true, lastSaid: "Wire the first real producer" }),
    chat({ id: "b", title: "make me a landing page", waiting: true }),
    chat({ id: "c", title: "Please check the CRM", working: true, waiting: true }),
    chat({ id: "d", title: "org page" }),
  ];

  it("keeps working, or waiting on you — and waiting wins when it is both", () => {
    expect(filterChats(items, "working", "").map((one) => one.id)).toEqual(["a"]);
    expect(filterChats(items, "waiting", "").map((one) => one.id)).toEqual(["b", "c"]);
    expect(filterChats(items, "all", "").length).toBe(4);
  });

  it("filters by title or by what he said, ignoring case", () => {
    expect(filterChats(items, "all", "PRODUCER").map((one) => one.id)).toEqual(["a"]);
    expect(filterChats(items, "all", "landing").map((one) => one.id)).toEqual(["b"]);
  });

  it("knows a pasted link from a title", () => {
    expect(looksLikeALink("<https://claude.ai/artifact/6JKF>")).toBe(true);
    expect(looksLikeALink("claude.ai/artifact/6JKF")).toBe(true);
    expect(looksLikeALink("make me a landing page")).toBe(false);
  });
});

const user = (text: string, at = ""): StoredTurn => ({ role: "user", at, parts: [{ kind: "text", text }] });

describe("whatYouAsked", () => {
  it("lists what you typed, in order, and counts the replies that only kept it going", () => {
    const { asks, left } = whatYouAsked([
      user("see current project and tell me the best method to add notifications", "t1"),
      { role: "assistant", parts: [{ kind: "text", text: "Here is a plan." }] },
      user("ok"),
      user("make me the backend for it please", "t2"),
      user("keep going"),
      { role: "system", parts: [{ kind: "text", text: "A reminder fired." }] },
      user("nice!"),
    ]);
    expect(asks).toEqual([
      { at: "t1", text: "see current project and tell me the best method to add notifications" },
      { at: "t2", text: "make me the backend for it please" },
    ]);
    expect(left).toBe(3);
  });
});

describe("filesWritten", () => {
  it("reads write, edit and multi-edit calls, newest first, each file once", () => {
    const tool = (name: string, args: Record<string, unknown>) => ({ kind: "tool" as const, id: name, name, arguments: args });
    const files = filesWritten([
      { role: "assistant", at: "11:47", parts: [tool("write_file", { path: ".kith/screens/notifications.html" })] },
      { role: "assistant", at: "12:24", parts: [tool("read_file", { paths: ["a.py"] }), tool("write_file", { path: "stage.py" })] },
      {
        role: "assistant",
        at: "13:05",
        parts: [tool("edit_files", { edits: [{ path: "apps.py" }, { path: "tasks.py" }] })],
      },
      { role: "assistant", at: "13:08", parts: [tool("edit_file", { path: "tasks.py" })] },
    ]);
    expect(files).toEqual([
      { path: "tasks.py", at: "13:08" },
      { path: "apps.py", at: "13:05" },
      { path: "stage.py", at: "12:24" },
      { path: ".kith/screens/notifications.html", at: "11:47" },
    ]);
  });
});

describe("insideProject", () => {
  it("reads relative to the project's folder, and with ~ outside it", () => {
    expect(insideProject("/Users/me/Kith/pf/.kith/screens/51.html", "/Users/me/Kith/pf")).toBe(".kith/screens/51.html");
    expect(insideProject("/Users/me/Kith/pf/.kith/a.md", "/Users/me/Kith/pf/")).toBe(".kith/a.md");
    expect(insideProject("/Users/me/Kith/other/a.md", "/Users/me/Kith/pf")).toBe("~/Kith/other/a.md");
    // A sibling whose name starts the same is not inside.
    expect(insideProject("/Users/me/Kith/pf2/a.md", "/Users/me/Kith/pf")).toBe("~/Kith/pf2/a.md");
  });
});

describe("plainText", () => {
  it("flattens his markdown to one line for a clamp", () => {
    expect(plainText("## Goal\n- **Ship** it\n- see [the doc](http://x)")).toBe("Goal Ship it see the doc");
  });
});
