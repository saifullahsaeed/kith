/**
 * What a merged tool's call draws when it is opened: the same card, and the same arguments, as
 * the old tool it replaced.
 *
 * The row's words are pinned in `lib/tool-legacy.test.ts`. This is the other half — the cards are
 * keyed on the old names (`ProcessCard` on `check_process`, `MemoriesCard` on `recall`), and the
 * arguments panel would grow an `action` row the old call never had. The same result goes in
 * under both spellings and the markup has to come out identical.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ToolArgs, ToolResultBody } from "./tool-result";

const ok = (result: unknown) => ({ ok: true, result });

type Args = Record<string, unknown>;
interface Twin {
  merged: [string, Args];
  old: [string, Args];
  result: unknown;
  /** Text only the tool's own card draws, so a twin that agreed by both falling back fails. */
  card: string | RegExp;
}

const TWINS: Record<string, Twin> = {
  "process check": {
    merged: ["process", { action: "check", name: "dev" }],
    old: ["check_process", { name: "dev" }],
    result: ok({ name: "dev", alive: true, for: "59s", output: "GET / 200" }),
    card: "running · 59s",
  },
  "process start": {
    merged: ["process", { action: "start", command: "npm run dev", name: "dev" }],
    old: ["start_process", { command: "npm run dev", name: "dev" }],
    result: ok({ name: "dev", command: "npm run dev", alive: true, for: "2s", output: "VITE ready in 300 ms" }),
    card: "$ npm run dev",
  },
  "agents wait": {
    merged: ["agents", { action: "wait", minutes: 10 }],
    old: ["wait_for_agents", { minutes: 10 }],
    result: ok({ arrived: "api finished — it is below." }),
    card: /api finished/,
  },
  "agents message": {
    merged: ["agents", { action: "message", messages: [{ agent: "api", text: "go on" }] }],
    old: ["message_agents", { messages: [{ agent: "api", text: "go on" }] }],
    result: ok({ messages: [{ agent: "api", delivered: "steered it" }] }),
    card: /steered it/,
  },
  "memory remember": {
    merged: ["memory", { action: "remember", content: "He runs the suite in the background.", level: "core" }],
    old: ["remember", { content: "He runs the suite in the background.", level: "core" }],
    result: ok({ id: 7, content: "He runs the suite in the background.", level: "core", importance: 0.7 }),
    card: "#7",
  },
  "memory recall": {
    merged: ["memory", { action: "recall", query: "test suite" }],
    old: ["recall", { query: "test suite" }],
    result: ok([{ id: 7, content: "He runs the suite in the background.", level: "core", score: 0.82 }]),
    card: "0.82",
  },
  "symbols find": {
    merged: ["symbols", { action: "find", name: "legacyCall", path: "src/lib" }],
    old: ["find_symbol", { name: "legacyCall", path: "src/lib" }],
    result: ok({
      engine: "ctags",
      definitions: [{ path: "tool-legacy.ts", line: 51, text: "export function legacyCall(" }],
      references: [{ path: "tool-row.ts", line: 178, text: "legacyCall(name, args)" }],
    }),
    card: "defined · 1",
  },
  "symbols rename": {
    merged: ["symbols", { action: "rename", path: "src/a.ts", name: "oldName", new_name: "newName" }],
    old: ["rename_symbol", { path: "src/a.ts", symbol: "oldName", new_name: "newName" }],
    result: ok({ renamed: 4, files: ["src/a.ts", "src/b.ts"] }),
    card: /renamed/,
  },
  "schedule list": {
    merged: ["schedule", { action: "list" }],
    old: ["list_schedules", {}],
    result: ok({ standing: 1, items: [{ id: 3, note: "Brief me", kind: "repeating", daily_at: "07:30" }] }),
    card: "Brief me",
  },
  "design_system read, by default": {
    merged: ["design_system", {}],
    old: ["read_design_system", {}],
    result: ok({ name: "Graphite", colors: { ink: "#111111", paper: "#fafafa" } }),
    card: "Graphite",
  },

  // The second round: `search`, `check`, `design`, `agents` + `start`, and `shell` as `process`.
  "search text": {
    merged: ["search", { action: "text", patterns: ["legacyCall"], path: "src" }],
    old: ["grep", { patterns: ["legacyCall"], path: "src" }],
    result: ok("src/lib/tool-legacy.ts:51:export function legacyCall(\nsrc/lib/tool-row.ts:178:legacyCall(name, args)"),
    card: /tool-legacy\.ts/,
  },
  "search files": {
    merged: ["search", { action: "files", patterns: ["**/*.tsx"], path: "src" }],
    old: ["glob", { pattern: "**/*.tsx", path: "src" }],
    result: ok("src/a.tsx\nsrc/b.tsx"),
    card: /a\.tsx/,
  },
  "edit_files rename": {
    merged: ["edit_files", { rename: { path: "src/a.ts", name: "oldName", new_name: "newName" } }],
    old: ["rename_symbol", { path: "src/a.ts", symbol: "oldName", new_name: "newName" }],
    result: ok({ renamed: 4, files: ["src/a.ts", "src/b.ts"] }),
    card: /renamed/,
  },
  "check tests": {
    merged: ["check", { action: "tests", path: "ui", filter: "tool-legacy" }],
    old: ["run_tests", { path: "ui", filter: "tool-legacy" }],
    result: ok({ runner: "vitest", ok: false, passed: 7, failed: 1 }),
    card: "7 passed",
  },
  "check code": {
    merged: ["check", { action: "code", path: "src/a.ts" }],
    old: ["check_code", { path: "src/a.ts" }],
    result: ok({ engine: "language server", clean: true, problems: [] }),
    card: "No problems",
  },
  "design icons": {
    merged: ["design", { action: "icons", names: ["inbox"], size: 20 }],
    old: ["find_icons", { names: ["inbox"], size: 20 }],
    result: ok({ icons: [{ for: "inbox", icon: "inbox", svg: "<svg></svg>", alternatives: ["mail"] }] }),
    card: /inbox/,
  },
  "agents start": {
    merged: ["agents", { action: "start", new: [{ name: "api", task: "Build the REST routes." }] }],
    old: ["start_agents", { agents: [{ name: "api", task: "Build the REST routes." }] }],
    result: ok({ agents: [{ name: "api", id: "a1", workspace: "own", folder: "/x/wt/api", branch: "kith/api" }] }),
    card: "kith/api",
  },
  "agents stop, by names": {
    merged: ["agents", { action: "stop", names: ["api", "web"] }],
    old: ["stop_agents", { agents: ["api", "web"] }],
    result: ok({ stopped: ["api"], unknown: ["web"] }),
    card: /api/,
  },
  "shell background": {
    merged: ["shell", { command: "npm run dev", background: true, name: "dev" }],
    old: ["start_process", { command: "npm run dev", name: "dev" }],
    result: ok({ name: "dev", command: "npm run dev", alive: true, for: "2s", output: "VITE ready in 300 ms" }),
    card: "$ npm run dev",
  },
  "shell follow": {
    merged: ["shell", { name: "dev" }],
    old: ["check_process", { name: "dev" }],
    result: ok({ name: "dev", alive: true, for: "59s", output: "GET / 200" }),
    card: "running · 59s",
  },
  "shell stop": {
    merged: ["shell", { name: "dev", stop: true }],
    old: ["stop_process", { name: "dev" }],
    result: ok({ stopped: "dev", ranFor: "2m" }),
    card: /2m/,
  },
};

describe("a merged tool's result draws as its old twin's", () => {
  it.each(Object.entries(TWINS))("%s", (_, { merged, old, result, card }) => {
    const before = render(<ToolResultBody name={old[0]} args={old[1]} result={result} />);
    const expected = before.container.innerHTML;
    before.unmount();

    const after = render(<ToolResultBody name={merged[0]} args={merged[1]} result={result} />);
    expect(after.container.innerHTML).toBe(expected);
    expect(screen.getAllByText(card).length).toBeGreaterThan(0);
  });
});

describe("a merged tool's arguments read as its old twin's", () => {
  it.each(Object.entries(TWINS))("%s", (_, { merged, old }) => {
    const before = render(<ToolArgs toolName={old[0]} argsText={JSON.stringify(old[1])} />);
    const expected = before.container.innerHTML;
    before.unmount();

    const after = render(<ToolArgs toolName={merged[0]} argsText={JSON.stringify(merged[1])} />);
    expect(after.container.innerHTML).toBe(expected);
    expect(after.container.textContent ?? "").not.toMatch(/\baction\b/);
  });

  it("still shows what the old call showed — a merge does not empty the panel", () => {
    render(<ToolArgs toolName="symbols" argsText={JSON.stringify(TWINS["symbols rename"]!.merged[1])} />);
    expect(screen.getByText("newName")).toBeInTheDocument();
    // The symbol itself is the row's subject, so it is not printed twice — as with `rename_symbol`.
    expect(screen.queryByText("oldName")).not.toBeInTheDocument();
  });
});
