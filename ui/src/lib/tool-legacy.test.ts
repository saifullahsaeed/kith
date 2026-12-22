import { describe, expect, it } from "vitest";

import { describeCall, summariseRun } from "@/lib/tool-language";
import { legacyCall, legacyName } from "@/lib/tool-legacy";
import { digestOf, outcomeOf } from "@/lib/tool-row";

/**
 * A call to a merged tool reads exactly as its old twin did.
 *
 * On 2026-12-06 the tool families became one tool each with an `action`, and the server answers
 * a merged call with the old tool's result byte for byte. So for each pair below the same result
 * goes in under both spellings, and the row — phrase, subject, icon, digest, how it ended — has to
 * come out identical. The results are the server's shapes, trimmed.
 */

const ok = (result: unknown) => ({ ok: true, result });

type Args = Record<string, unknown>;
interface Twin {
  merged: [string, Args];
  old: [string, Args];
  result: unknown;
}

const TWINS: Record<string, Twin> = {
  "process check": {
    merged: ["process", { action: "check", name: "dev" }],
    old: ["check_process", { name: "dev" }],
    result: ok({ name: "dev", alive: true, for: "59s", note: "still running; nothing new since you last looked" }),
  },
  "process start": {
    merged: ["process", { action: "start", command: "npm run dev", name: "dev" }],
    old: ["start_process", { command: "npm run dev", name: "dev" }],
    result: ok({ name: "dev", command: "npm run dev", alive: true, for: "2s", output: "VITE ready in 300 ms" }),
  },
  "process stop": {
    merged: ["process", { action: "stop", name: "dev" }],
    old: ["stop_process", { name: "dev" }],
    result: ok({ stopped: "dev", ranFor: "2m" }),
  },
  "agents wait": {
    merged: ["agents", { action: "wait", minutes: 10 }],
    old: ["wait_for_agents", { minutes: 10 }],
    result: ok({ arrived: "api finished — it is below." }),
  },
  "agents message": {
    merged: ["agents", { action: "message", messages: [{ agent: "api", text: "go on" }] }],
    old: ["message_agents", { messages: [{ agent: "api", text: "go on" }] }],
    result: ok({ messages: [{ agent: "api", delivered: "steered it" }] }),
  },
  "agents stop": {
    merged: ["agents", { action: "stop", agents: ["all"] }],
    old: ["stop_agents", { agents: ["all"] }],
    result: ok({ stopped: ["api", "web"], unknown: [] }),
  },
  "agents close": {
    merged: ["agents", { action: "close", agents: ["api"] }],
    old: ["close_agents", { agents: ["api"] }],
    result: ok({ closed: [], refused: [{ agent: "api", why: "not merged" }] }),
  },
  "memory remember": {
    merged: ["memory", { action: "remember", content: "He runs the suite in the background.", level: "core" }],
    old: ["remember", { content: "He runs the suite in the background.", level: "core" }],
    result: ok({ id: 7, content: "He runs the suite in the background.", level: "core", importance: 0.7 }),
  },
  "memory recall": {
    merged: ["memory", { action: "recall", query: "test suite" }],
    old: ["recall", { query: "test suite" }],
    result: ok([{ id: 7, content: "He runs the suite in the background.", level: "core", score: 0.82 }]),
  },
  "memory forget": {
    merged: ["memory", { action: "forget", id: 7 }],
    old: ["forget", { id: 7 }],
    result: ok({ forgotten: false }),
  },
  "memory set_level": {
    merged: ["memory", { action: "set_level", id: 7, level: "recall" }],
    old: ["set_memory_level", { id: 7, level: "recall" }],
    result: ok({ id: 7, level: "recall" }),
  },
  "symbols find": {
    merged: ["symbols", { action: "find", name: "legacyCall", path: "src/lib" }],
    old: ["find_symbol", { name: "legacyCall", path: "src/lib" }],
    result: ok({
      engine: "ctags",
      definitions: [{ path: "tool-legacy.ts", line: 51, text: "export function legacyCall(" }],
      references: [{ path: "tool-row.ts", line: 178, text: "legacyCall(name, args)" }],
    }),
  },
  "symbols find, by default": {
    merged: ["symbols", { name: "legacyCall" }],
    old: ["find_symbol", { name: "legacyCall" }],
    result: ok({ definitions: [], references: [] }),
  },
  // The one argument that changed its name: `rename_symbol` said `symbol`, `symbols` says `name`.
  "symbols rename": {
    merged: ["symbols", { action: "rename", path: "src/a.ts", name: "oldName", new_name: "newName" }],
    old: ["rename_symbol", { path: "src/a.ts", symbol: "oldName", new_name: "newName" }],
    result: ok({ renamed: 4, files: ["src/a.ts", "src/b.ts"] }),
  },
  "symbols install": {
    merged: ["symbols", { action: "install", path: "src/a.ts", confirm: true }],
    old: ["install_language_support", { path: "src/a.ts", confirm: true }],
    result: ok({ installed: true }),
  },
  "schedule set, by default": {
    merged: ["schedule", { note: "Brief me", daily_at: "07:30" }],
    old: ["schedule", { note: "Brief me", daily_at: "07:30" }],
    result: ok({ id: 3, fires: "every day at 07:30", kind: "repeating" }),
  },
  "schedule set, named": {
    merged: ["schedule", { action: "set", note: "Brief me", daily_at: "07:30" }],
    old: ["schedule", { note: "Brief me", daily_at: "07:30" }],
    result: ok({ id: 3, fires: "every day at 07:30", kind: "repeating" }),
  },
  "schedule list": {
    merged: ["schedule", { action: "list" }],
    old: ["list_schedules", {}],
    result: ok({ standing: 2, total: 1, items: [] }),
  },
  "schedule cancel": {
    merged: ["schedule", { action: "cancel", id: 3, kind: "repeating" }],
    old: ["cancel_schedule", { id: 3, kind: "repeating" }],
    result: ok({ cancelled: true }),
  },
  "project create": {
    merged: ["project", { action: "create", name: "Ironline" }],
    old: ["create_project", { name: "Ironline" }],
    result: ok({ id: 35, name: "Ironline", status: "active" }),
  },
  "project list": {
    merged: ["project", { action: "list" }],
    old: ["list_projects", {}],
    result: ok({ total: 4, items: [] }),
  },
  "project update": {
    merged: ["project", { action: "update", id: 35, status: "paused" }],
    old: ["update_project", { id: 35, status: "paused" }],
    result: ok({ id: 35, status: "paused" }),
  },
  "design_system read, by default": {
    merged: ["design_system", {}],
    old: ["read_design_system", {}],
    result: ok({ name: "Graphite", colors: { ink: "#111", paper: "#fafafa" } }),
  },
  "design_system update": {
    merged: ["design_system", { action: "update", colors: { ink: "#000" } }],
    old: ["update_design_system", { colors: { ink: "#000" } }],
    result: ok({ colors: ["ink"], components: [] }),
  },

  // The second round, the same day: tools folded into ones that already did their job.
  "search files": {
    merged: ["search", { action: "files", patterns: ["**/*.tsx"], path: "src" }],
    old: ["glob", { pattern: "**/*.tsx", path: "src" }],
    result: ok("src/a.tsx\nsrc/b.tsx"),
  },
  // No patterns lists the folder, which was `list_files`.
  "search files, a folder": {
    merged: ["search", { action: "files", path: "src" }],
    old: ["list_files", { path: "src" }],
    result: ok("under src\na.tsx\nb.tsx"),
  },
  "search text": {
    merged: ["search", { action: "text", patterns: ["legacyCall"], path: "src", glob: "*.ts" }],
    old: ["grep", { patterns: ["legacyCall"], path: "src", glob: "*.ts" }],
    result: ok("src/lib/tool-legacy.ts:51:export function legacyCall(\nsrc/lib/tool-row.ts:178:legacyCall(name, args)"),
  },
  "search definitions": {
    merged: ["search", { action: "definitions", name: "legacyCall", path: "src/lib", near_line: 51 }],
    old: ["find_symbol", { name: "legacyCall", path: "src/lib", near_line: 51 }],
    result: ok({ definitions: [{ path: "tool-legacy.ts", line: 51, text: "export function legacyCall(" }], references: [] }),
  },
  "search rename": {
    merged: ["search", { action: "rename", path: "src/a.ts", name: "oldName", new_name: "newName" }],
    old: ["rename_symbol", { path: "src/a.ts", symbol: "oldName", new_name: "newName" }],
    result: ok({ renamed: 4, files: ["src/a.ts", "src/b.ts"] }),
  },
  // Renaming moved again: `edit_files` with a `rename` object, beside no edits.
  "edit_files rename": {
    merged: ["edit_files", { rename: { path: "src/a.ts", name: "oldName", new_name: "newName", near_line: 12 } }],
    old: ["rename_symbol", { path: "src/a.ts", symbol: "oldName", new_name: "newName", near_line: 12 }],
    result: ok({ renamed: 4, files: ["src/a.ts", "src/b.ts"] }),
  },
  "check tests": {
    merged: ["check", { action: "tests", path: "ui", filter: "tool-legacy" }],
    old: ["run_tests", { path: "ui", filter: "tool-legacy" }],
    result: ok({ runner: "vitest", passed: 7, failed: 1 }),
  },
  "check code": {
    merged: ["check", { action: "code", path: "src/a.ts" }],
    old: ["check_code", { path: "src/a.ts" }],
    result: ok({ engine: "language server", clean: false, errors: 2, warnings: 0, problems: [{}, {}] }),
  },
  "design read": {
    merged: ["design", { action: "read" }],
    old: ["read_design_system", {}],
    result: ok({ name: "Graphite", colors: { ink: "#111", paper: "#fafafa" } }),
  },
  "design update": {
    merged: ["design", { action: "update", colors: { ink: "#000" } }],
    old: ["update_design_system", { colors: { ink: "#000" } }],
    result: ok({ colors: ["ink"], components: [] }),
  },
  "design icons": {
    merged: ["design", { action: "icons", names: ["search", "inbox"], size: 20 }],
    old: ["find_icons", { names: ["search", "inbox"], size: 20 }],
    result: ok({ icons: [{ for: "search", icon: "search", svg: "<svg/>" }, { for: "inbox", icon: null }] }),
  },
  "design show": {
    merged: ["design", { action: "show", files: [".kith/screens/a.html"], note: "Two takes" }],
    old: ["show_canvas", { files: [".kith/screens/a.html"], note: "Two takes" }],
    result: ok({ shown: true, board: "chat-c1", designs: [{ title: "a", file: ".kith/screens/a.html" }] }),
  },
  // `show` left `design` on 2026-12-20: shown files are a temporary canvas, read as the old call.
  "canvas open with files": {
    merged: ["canvas", { action: "open", files: [".kith/screens/a.html"], title: "Two takes" }],
    old: ["show_canvas", { files: [".kith/screens/a.html"], note: "Two takes" }],
    result: ok({
      temporary: true,
      shown: true,
      board: "adhoc-0123456789abcdef",
      designs: [{ title: "a", file: "/p/.kith/screens/a.html" }],
    }),
  },
  // `start` takes its list as `new` now; the old tool called it `agents`.
  "agents start": {
    merged: ["agents", { action: "start", new: [{ name: "api", task: "Build the routes" }, { name: "web", task: "The screen" }], wait: false }],
    old: ["start_agents", { agents: [{ name: "api", task: "Build the routes" }, { name: "web", task: "The screen" }], wait: false }],
    result: ok({ agents: [{ name: "api", id: "a1" }, { name: "web", error: "taken" }] }),
  },
  // `stop` and `close` call their list `names` now; the old tools called it `agents`.
  "agents stop, by names": {
    merged: ["agents", { action: "stop", names: ["all"] }],
    old: ["stop_agents", { agents: ["all"] }],
    result: ok({ stopped: ["api", "web"], unknown: [] }),
  },
  "agents close, by names": {
    merged: ["agents", { action: "close", names: ["api"] }],
    old: ["close_agents", { agents: ["api"] }],
    result: ok({ closed: ["api"], refused: [] }),
  },
  // `process` is `shell` now, told apart by its arguments rather than an action.
  "shell background": {
    merged: ["shell", { command: "npm run dev", background: true, name: "dev" }],
    old: ["start_process", { command: "npm run dev", name: "dev" }],
    result: ok({ name: "dev", command: "npm run dev", alive: true, for: "2s", output: "VITE ready in 300 ms" }),
  },
  "shell follow": {
    merged: ["shell", { name: "dev", wait: 30 }],
    old: ["check_process", { name: "dev", wait: 30 }],
    result: ok({ name: "dev", alive: true, for: "59s", note: "still running; nothing new since you last looked" }),
  },
  "shell stop": {
    merged: ["shell", { name: "dev", stop: true }],
    old: ["stop_process", { name: "dev" }],
    result: ok({ stopped: "dev", ranFor: "2m" }),
  },
};

describe("a merged tool's call reads as its old twin", () => {
  it.each(Object.entries(TWINS))("%s", (_, { merged, old, result }) => {
    const root = "/Users/someone/project";
    // The call itself, name and arguments, is the old one exactly — then everything drawn from it is.
    expect(legacyCall(merged[0], merged[1])).toEqual({ name: old[0], args: old[1] });
    expect(describeCall(merged[0], merged[1], root)).toEqual(describeCall(old[0], old[1], root));
    expect(digestOf(merged[0], merged[1], result)).toEqual(digestOf(old[0], old[1], result));
    expect(outcomeOf(merged[0], result)).toEqual(outcomeOf(old[0], result));
    expect(summariseRun([legacyName(merged[0], merged[1])])).toEqual(summariseRun([old[0]]));
  });

  it("says what each of the pinned twins said before the merge", () => {
    // Spelled out for the four the change was asked for, so a twin that agreed by both being
    // wrong would still fail here.
    expect(describeCall("process", { action: "check", name: "dev" })).toMatchObject({ verb: "checked on", subject: "dev", doing: "checking on" });
    expect(describeCall("process", { action: "start", name: "dev", command: "npm run dev" })).toMatchObject({ verb: "started", subject: "dev" });
    expect(digestOf("process", { action: "check" }, TWINS["process check"]!.result)).toBe("running · 59s · nothing new");
    expect(describeCall("agents", { action: "wait", minutes: 10 })).toMatchObject({ verb: "left it to his agents", group: "agents" });
    expect(digestOf("agents", { action: "wait" }, TWINS["agents wait"]!.result)).toBe("api finished");
    expect(describeCall("agents", { action: "message", messages: [{ agent: "api", text: "go" }] })).toMatchObject({ verb: "messaged", subject: "api" });
    expect(describeCall("agents", { action: "stop", agents: ["all"] }).subject).toBe("every agent");
    expect(describeCall("memory", { action: "recall", query: "test suite" })).toMatchObject({ verb: "searched his memory for", subject: "test suite" });
    expect(digestOf("memory", { action: "recall" }, TWINS["memory recall"]!.result)).toBe("1 memory");
    expect(describeCall("memory", { action: "remember", content: "x" })).toMatchObject({ verb: "remembered", subject: "x" });
    expect(describeCall("symbols", { action: "find", name: "legacyCall" })).toMatchObject({ verb: "traced every use of", subject: "legacyCall" });
    expect(describeCall("symbols", { action: "rename", name: "oldName", new_name: "n" })).toMatchObject({ verb: "renamed", subject: "oldName" });
    // The second round.
    expect(describeCall("search", { action: "text", patterns: ["legacyCall"] })).toMatchObject({ verb: "searched files for", subject: "legacyCall", group: "search" });
    expect(describeCall("search", { action: "files", patterns: ["**/*.tsx"] })).toMatchObject({ verb: "looked for files matching", subject: "**/*.tsx" });
    expect(describeCall("search", { action: "definitions", name: "legacyCall" })).toMatchObject({ verb: "traced every use of", subject: "legacyCall" });
    expect(describeCall("edit_files", { rename: { path: "a.ts", name: "oldName", new_name: "n" } })).toMatchObject({ verb: "renamed", subject: "oldName", group: "files" });
    expect(digestOf("edit_files", { rename: { name: "x" } }, TWINS["edit_files rename"]!.result)).toBe("4 places · 2 files");
    expect(describeCall("check", { action: "tests", path: "ui" })).toMatchObject({ verb: "ran the tests in", subject: "ui" });
    expect(digestOf("check", { action: "tests" }, TWINS["check tests"]!.result)).toBe("7 passed · 1 failed");
    expect(describeCall("check", { action: "code", path: "src/a.ts" })).toMatchObject({ verb: "checked the code", subject: "src/a.ts" });
    expect(describeCall("design", { action: "show", files: ["a.html"] })).toMatchObject({ verb: "opened the canvas" });
    expect(describeCall("design", { action: "icons", names: ["inbox"] })).toMatchObject({ verb: "found icons" });
    expect(describeCall("design", { action: "read" })).toMatchObject({ verb: "read the design system" });
    expect(describeCall("agents", { action: "start", new: [{ name: "api" }, { name: "web" }] })).toMatchObject({ verb: "started agents", subject: "api, web" });
    expect(describeCall("agents", { action: "stop", names: ["all"] }).subject).toBe("every agent");
    expect(describeCall("shell", { command: "npm run dev", background: true, name: "dev" })).toMatchObject({ verb: "started", subject: "dev" });
    expect(describeCall("shell", { name: "dev" })).toMatchObject({ verb: "checked on", subject: "dev", doing: "checking on" });
    expect(describeCall("shell", { name: "dev", stop: true })).toMatchObject({ verb: "stopped", subject: "dev" });
    expect(digestOf("shell", { name: "dev" }, TWINS["shell follow"]!.result)).toBe("running · 59s · nothing new");
  });

  it("counts a family's actions as the kinds of work they were", () => {
    // `symbols` spans groups: a rename is a file, a find a search, an install a command.
    const names = [
      legacyName("symbols", { action: "find" }),
      legacyName("symbols", { action: "rename" }),
      legacyName("symbols", { action: "install" }),
    ];
    expect(summariseRun(names).text).toBe(summariseRun(["find_symbol", "rename_symbol", "install_language_support"]).text);
    expect(summariseRun(names).text).toBe("1 search · 1 file · 1 command");
    // And `search` and `shell` the same way: a rename is a file, a background start a command.
    const second = [
      legacyName("search", { action: "text", patterns: ["x"] }),
      legacyName("search", { action: "rename" }),
      legacyName("shell", { command: "npm run dev", background: true, name: "dev" }),
    ];
    expect(summariseRun(second).text).toBe(summariseRun(["grep", "rename_symbol", "start_process"]).text);
  });
});

describe("a canvas call", () => {
  it("is the canvas, unless it is the old show call", () => {
    expect(legacyCall("canvas", { action: "open", title: "Sign-in flow" })).toEqual({
      name: "canvas",
      args: { action: "open", title: "Sign-in flow" },
    });
    expect(legacyCall("canvas", { action: "open", files: ["/p/a.html"] })).toEqual({
      name: "show_canvas",
      args: { files: ["/p/a.html"] },
    });
    expect(describeCall("canvas", { action: "add", artboards: [{ file: "A.dc.html" }] })).toMatchObject({
      verb: "worked on the canvas",
    });
    expect(describeCall("canvas", { action: "open", files: ["/p/a.html"] })).toMatchObject({ verb: "opened the canvas" });
  });
});

describe("reading a merged call back as the old one", () => {
  it("drops the action and gives renamed arguments their old names, in place", () => {
    expect(legacyCall("symbols", { action: "rename", path: "a.ts", name: "x", new_name: "y" })).toEqual({
      name: "rename_symbol",
      args: { path: "a.ts", symbol: "x", new_name: "y" },
    });
    expect(Object.keys(legacyCall("symbols", { action: "rename", path: "a.ts", name: "x", new_name: "y" }).args)).toEqual([
      "path",
      "symbol",
      "new_name",
    ]);
  });

  it("only renames for the action that renamed it", () => {
    expect(legacyCall("symbols", { action: "find", name: "x" })).toEqual({ name: "find_symbol", args: { name: "x" } });
    expect(legacyCall("search", { action: "definitions", name: "x" })).toEqual({ name: "find_symbol", args: { name: "x" } });
    // This morning's `agents` start and stop said `agents`, and still read as they did.
    expect(legacyCall("agents", { action: "stop", agents: ["api"] })).toEqual({ name: "stop_agents", args: { agents: ["api"] } });
    expect(legacyCall("agents", { action: "start", agents: [{ name: "api", task: "x" }], folder: "web" })).toEqual({
      name: "start_agents",
      args: { agents: [{ name: "api", task: "x" }], folder: "web" },
    });
    expect(describeCall("agents", { action: "start", agents: [{ name: "api" }] })).toMatchObject({ verb: "started agents", subject: "api" });
  });

  it("keeps every pattern of a several-pattern file search, under the old name", () => {
    // `glob` took one `pattern`; dropping all but the first would hide the rest from the row
    // and from the arguments panel both.
    const call = legacyCall("search", { action: "files", patterns: ["**/*.ts", "**/*.tsx"], path: "src" });
    expect(call).toEqual({ name: "glob", args: { pattern: ["**/*.ts", "**/*.tsx"], path: "src" } });
    expect(describeCall("search", { action: "files", patterns: ["**/*.ts", "**/*.tsx"] }).subject).toBe("**/*.ts, **/*.tsx");
    // The server takes a bare string for a list of one.
    expect(legacyCall("search", { action: "files", patterns: "*.md" })).toEqual({ name: "glob", args: { pattern: "*.md" } });
  });

  it("names a background command that was given no name, as the server does", () => {
    expect(legacyCall("shell", { command: "npm run dev -- --port 5173", background: true })).toEqual({
      name: "start_process",
      args: { command: "npm run dev -- --port 5173", name: "npm-run-dev-port-5173" },
    });
  });

  it("reads a line typed into a terminal as typing, not as a check on it", () => {
    expect(legacyCall("shell", { name: "aws", input: "aws sso login" })).toEqual({
      name: "type_in_terminal",
      args: { name: "aws", input: "aws sso login" },
    });
    const back = ok({ name: "aws", terminal: true, alive: true, output: "", note: "back at the prompt" });
    expect(digestOf("shell", { name: "aws", input: "ls" }, back)).toBe("back at the prompt");
  });

  it("reads a shell call with no command and no name as checking on every process, as the server runs it", () => {
    expect(legacyCall("shell", {})).toEqual({ name: "check_process", args: {} });
    const listing = ok({ running: [{ name: "dev", alive: true }, { name: "db", alive: false }] });
    expect(digestOf("shell", {}, listing)).toBe(digestOf("check_process", {}, listing));
    expect(digestOf("shell", {}, listing)).toBe("1 running");
  });

  it("leaves an ordinary edit as edit_files", () => {
    const edits = { edits: [{ path: "a.ts", old: "x", new: "y" }] };
    expect(legacyCall("edit_files", edits)).toEqual({ name: "edit_files", args: edits });
    expect(legacyCall("edit_files", { rename: null, ...edits })).toEqual({ name: "edit_files", args: { rename: null, ...edits } });
  });

  it("leaves a plain shell command as shell", () => {
    expect(legacyCall("shell", { command: "ls", background: false })).toEqual({ name: "shell", args: { command: "ls", background: false } });
    expect(legacyCall("shell", { command: "ls", name: "x" })).toEqual({ name: "shell", args: { command: "ls", name: "x" } });
  });

  it("uses the default action where there is one, as the server does", () => {
    expect(legacyName("schedule", {})).toBe("schedule");
    expect(legacyName("schedule", { action: "" })).toBe("schedule");
    expect(legacyName("symbols", {})).toBe("find_symbol");
    expect(legacyName("design_system", undefined)).toBe("read_design_system");
  });

  it("leaves a call it cannot place as it was, so it reads by its own phrase", () => {
    // `process`, `memory`, `project` and `agents` have no default: an action is required.
    expect(legacyCall("process", { name: "dev" })).toEqual({ name: "process", args: { name: "dev" } });
    expect(legacyCall("memory", { action: "dream" })).toEqual({ name: "memory", args: { action: "dream" } });
    expect(describeCall("process", { name: "dev" })).toMatchObject({ verb: "looked after", subject: "dev", group: "shell" });
    expect(describeCall("memory", { action: "dream" })).toMatchObject({ verb: "worked with his memory", group: "memory" });
    // Nor do `search`, `check` and `design`, so a call naming no action reads by their own entries.
    expect(legacyCall("search", { patterns: ["x"] })).toEqual({ name: "search", args: { patterns: ["x"] } });
    expect(legacyCall("check", { path: "ui" })).toEqual({ name: "check", args: { path: "ui" } });
    expect(legacyCall("design", { action: "draw" })).toEqual({ name: "design", args: { action: "draw" } });
    expect(describeCall("search", { query: "x" })).toMatchObject({ verb: "searched the code", group: "search" });
    expect(describeCall("check", {})).toMatchObject({ verb: "checked his work", group: "shell" });
    expect(describeCall("design", {})).toMatchObject({ verb: "worked on the design", group: "files" });
  });

  it("leaves every other tool alone, old names included", () => {
    const args = { name: "dev" };
    expect(legacyCall("check_process", args)).toEqual({ name: "check_process", args });
    expect(legacyCall("shell", { command: "ls" })).toEqual({ name: "shell", args: { command: "ls" } });
    expect(legacyCall("start_agents", { action: "start" })).toEqual({ name: "start_agents", args: { action: "start" } });
  });
});
