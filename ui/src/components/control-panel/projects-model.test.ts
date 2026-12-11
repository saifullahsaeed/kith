/**
 * The rules the Projects list is drawn from (2026-10-01 redesign, less the project board): what
 * order a project comes in, and when an empty one folds away.
 */
import { describe, expect, it } from "vitest";

import type { ConversationSummary } from "@/lib/backend";
import type { BrainSnapshot } from "@/lib/backend/brain";
import { groupRows, plainLine, rowFor, shortDate, sortRows, whenLabel } from "./projects-model";

type Project = BrainSnapshot["projects"][number];

function project(id: number, name: string, updated = "2026-08-01T10:00:00Z"): Project {
  return {
    id,
    name,
    description: "",
    status: "active",
    directory: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: updated,
  };
}

function chat(projectId: number, updatedAt: string, title = "a chat"): ConversationSummary {
  return {
    id: `c-${updatedAt}`,
    title,
    sessionId: "s",
    createdAt: updatedAt,
    updatedAt,
    messages: 2,
    lastSaid: "",
    transcript: "",
    projectId,
    working: false,
    waiting: false,
    parentId: null,
    agentName: "",
    agentState: "",
    agents: 0,
    agentsWorking: 0,
  };
}

describe("a row", () => {
  it("is last active at whichever moved latest: the project or a conversation", () => {
    const p = project(1, "Vigil", "2026-09-01T00:00:00Z");
    expect(rowFor(p, [chat(1, "2026-09-20T00:00:00Z")]).lastActive).toBe(Date.parse("2026-09-20T00:00:00Z"));
    expect(rowFor(p, []).lastActive).toBe(Date.parse("2026-09-01T00:00:00Z"));
  });

  it("puts its newest conversation first whatever order the listing came in", () => {
    const row = rowFor(project(1, "Vigil"), [chat(1, "2026-09-01T00:00:00Z", "old"), chat(1, "2026-09-22T00:00:00Z", "new")]);
    expect(row.chats.map((c) => c.title)).toEqual(["new", "old"]);
  });

  it("is empty only with no conversations, and the conversations known", () => {
    const p = project(1, "placeholder");
    expect(rowFor(p, []).empty).toBe(true);
    expect(rowFor(p, [chat(1, "2026-09-01T00:00:00Z")]).empty).toBe(false);
    // Still loading: not folded on a guess.
    expect(rowFor(p, [], false).empty).toBe(false);
  });

  it("reads its description as one line of plain text", () => {
    expect(plainLine("A **bold** plan with `code` and a [link](https://x.y).\n\n## Next\nMore")).toBe(
      "A bold plan with code and a link. Next More",
    );
  });
});

describe("sorting", () => {
  const a = rowFor(project(1, "Alpha", "2026-09-01T00:00:00Z"), []);
  const b = rowFor(project(2, "beta", "2026-09-20T00:00:00Z"), []);
  const c = rowFor(project(3, "Gamma", "2026-09-10T00:00:00Z"), []);

  it("by recency puts the most recently active first", () => {
    expect(sortRows([a, c, b], "recent").map((r) => r.name)).toEqual(["beta", "Gamma", "Alpha"]);
  });
  it("by name ignores case", () => {
    expect(sortRows([c, b, a], "name").map((r) => r.name)).toEqual(["Alpha", "beta", "Gamma"]);
  });
});

describe("grouping", () => {
  it("is one group, with the empty projects folded apart", () => {
    const busy = rowFor(project(1, "Sadeef One"), [chat(1, "2026-09-01T00:00:00Z")]);
    const empty = rowFor(project(4, "placeholder"), []);
    const { groups, folded } = groupRows([busy, empty]);
    expect(groups).toHaveLength(1);
    expect(groups[0]!.key).toBe("all");
    expect(groups[0]!.rows.map((r) => r.name)).toEqual(["Sadeef One"]);
    expect(folded.map((r) => r.name)).toEqual(["placeholder"]);
  });
});

describe("dates", () => {
  const now = new Date(2026, 9, 1, 15, 0).getTime();
  it("say the hour today, 'Yesterday', then a short date", () => {
    // ICU puts a narrow no-break space before "PM"; the words are what is being checked.
    expect(whenLabel(new Date(2026, 9, 1, 13, 9).getTime(), now, "en-US").replace(/\s/g, " ")).toBe("Today, 1:09 PM");
    expect(whenLabel(new Date(2026, 8, 30, 23, 0).getTime(), now, "en-US")).toBe("Yesterday");
    expect(whenLabel(new Date(2026, 8, 22, 9, 0).getTime(), now, "en-US")).toBe("Sep 22");
  });
  it("carry the year only when it is not this one", () => {
    expect(shortDate(new Date(2026, 7, 11).getTime(), now, "en-US")).toBe("Aug 11");
    expect(shortDate(new Date(2025, 7, 11).getTime(), now, "en-US")).toBe("Aug 11, 2025");
    expect(whenLabel(0, now)).toBe("");
  });
});
