import { describe, expect, it } from "vitest";

import { describeCall } from "@/lib/tool-language";
import { digestOf, fileOf, gitShortstat, outcomeOf, shortPath, splitDiff } from "@/lib/tool-row";

/**
 * Every sample here is a real result from his transcripts (server/data/conversations), trimmed.
 * The row is the thing he reads a hundred of per turn, so what it says is pinned per tool.
 */

const ok = (result: unknown) => ({ ok: true, result });

describe("how a call ended", () => {
  it("reads a failed envelope as failed, with the first line and no exception type", () => {
    const outcome = outcomeOf("glob", {
      ok: false,
      error: "WorkspaceError: /Users/saifullah/Kith is not a folder to search in",
    });
    expect(outcome).toEqual({ state: "failed", reason: "/Users/saifullah/Kith is not a folder to search in" });
  });

  it("tells a permission refusal from a failure", () => {
    const outcome = outcomeOf("shell", { ok: false, error: "He wants to run a command…", permission: { kind: "run" } });
    expect(outcome.state).toBe("denied");
  });

  it("sees a rule saying no inside a successful envelope", () => {
    // update_task refusing "done": this rendered as a neutral card, as if it had worked.
    const outcome = outcomeOf(
      "update_task",
      ok({ blocked: "1 of 9 requirements not met by your own account, so this is not done.", not_met: ["native app"] }),
    );
    expect(outcome).toEqual({ state: "refused", reason: "1 of 9 requirements not met by your own account, so this is not done." });
  });

  it("reads the landing reserve as a rule about the moment, not a broken tool", () => {
    const outcome = outcomeOf("web_search", {
      ok: false,
      error: "`web_search` is not available in this part of the turn — land what you have.",
    });
    expect(outcome.state).toBe("refused");
  });

  it("sees a browser page that did not load, though the plugin answered", () => {
    const outcome = outcomeOf("plugin__browser__open", { url: "http://x", failure: "net::ERR_CONNECTION_REFUSED" });
    expect(outcome).toEqual({ state: "failed", reason: "net::ERR_CONNECTION_REFUSED" });
  });

  it("names what a retired tool ran as", () => {
    const outcome = outcomeOf("view_task", ok({ id: 1, note: "`view_task` is now `list_tasks` — same job, so this ran as that." }));
    expect(outcome).toEqual({ state: "done", reason: "", ranAs: "list_tasks" });
  });

  it("leaves an ordinary success alone", () => {
    expect(outcomeOf("shell", ok({ exitCode: 1, output: "x" })).state).toBe("done");
  });
});

describe("the one fact on each row", () => {
  it("never repeats the subject", () => {
    const digest = digestOf("shell", { command: "npm test" }, ok({ exitCode: 2, output: "a\nb\nc" }));
    expect(digest).toBe("exit 2 · 3 lines");
    expect(digest).not.toContain("npm test");
  });

  it("counts an edit's lines and files", () => {
    const diff = "--- a (before)\n+++ a (after)\n@@ -1 +1 @@\n-old\n+new\n+more";
    expect(digestOf("edit_files", {}, ok({ files: 1, diff }))).toBe("+2 −1");
    expect(digestOf("edit_files", {}, ok({ files: 3, diff }))).toBe("+2 −1 · 3 files");
  });

  it("says what check_code found — it used to say '1 line to fix' for everything", () => {
    expect(
      digestOf("check_code", {}, ok({ engine: "language server", clean: false, errors: 2, warnings: 0, problems: [{}, {}] })),
    ).toBe("2 errors");
    expect(digestOf("check_code", {}, ok({ ran: "tsc", checker: "tsc", clean: true, problems: "" }))).toBe("clean · tsc");
  });

  it("counts the pages `show` put on the canvas", () => {
    expect(digestOf("show", {}, ok({ on_canvas: ["/w/a.html", "/w/b.html"] }))).toBe("2 pages on the canvas");
    expect(digestOf("show", {}, ok({ on_canvas: ["/w/a.html"], beside_chat: ["/w/r.pdf"] }))).toBe(
      "1 page on the canvas · 1 file beside the chat",
    );
  });

  it("puts a commit's stat in numbers", () => {
    expect(gitShortstat("3 files changed, 216 insertions(+), 83 deletions(-)")).toBe("3 files · +216 −83");
    expect(digestOf("commit", {}, ok({ committed: false, note: "x" }))).toBe("nothing to record");
  });

  it("reads test runs, finished and not", () => {
    expect(digestOf("run_tests", {}, ok({ runner: "pytest", ok: true, passed: 19 }))).toBe("19 passed");
    expect(digestOf("run_tests", {}, ok({ passed: 7, failed: 1 }))).toBe("7 passed · 1 failed");
    expect(digestOf("run_tests", {}, ok({ status: "running", for: "20s" }))).toBe("still running · 20s");
  });

  it("names the agents he started, and says how many could not be", () => {
    const args = { agents: [{ name: "api", task: "…" }, { name: "web", task: "…" }] };
    expect(describeCall("start_agents", args)).toMatchObject({ verb: "started agents", subject: "api, web" });
    expect(
      digestOf("start_agents", args, ok({ agents: [{ name: "api", id: "a1" }, { name: "web", error: "taken" }] })),
    ).toBe("1 started · 1 refused");
    expect(digestOf("start_agents", args, ok({ agents: [{ name: "web", error: "no repository here" }] }))).toBe(
      "no repository here",
    );
  });

  it("names who he messaged, and reads 'all' as every agent rather than as a name", () => {
    const messaged = describeCall("message_agents", { messages: [{ agent: "api", text: "go on" }] });
    expect(messaged).toMatchObject({ verb: "messaged", subject: "api", doing: "messaging" });
    expect(describeCall("stop_agents", { agents: ["all"] }).subject).toBe("every agent");
    expect(describeCall("close_agents", { agents: ["api"] }).subject).toBe("api");
    expect(digestOf("close_agents", {}, ok({ closed: [], refused: [{ agent: "api", why: "not merged" }] }))).toBe(
      "not merged",
    );
  });

  it("reads a background process", () => {
    expect(
      digestOf("check_process", {}, ok({ alive: true, for: "59s", note: "still running; nothing new since you last looked" })),
    ).toBe("running · 59s · nothing new");
    expect(digestOf("stop_process", {}, ok({ stopped: "x", ranFor: "2m" }))).toBe("after 2m");
  });

  it("gives the browser's answers words", () => {
    expect(digestOf("plugin__browser__open", {}, { url: "u", title: "Sadeef — AI-native ERP" })).toBe("Sadeef — AI-native ERP");
    expect(digestOf("plugin__browser__look", {}, { width: 1056, height: 660, shot: "/x.png" })).toBe("screenshot 1056×660");
    expect(digestOf("plugin__browser__click", { text: "Issue" }, { clicked: "", options: "Log in" })).toBe("nothing to click");
  });

  it("says when search itself is down rather than 1 item", () => {
    expect(digestOf("web_search", {}, ok([{ note: "every engine refused" }]))).toBe("search is down");
    expect(digestOf("web_search", {}, ok([{ title: "a", url: "b", snippet: "c" }]))).toBe("1 result");
  });

  it("counts grep matches and ignores pattern headers", () => {
    const text = "===== foo =====\na.py:3:foo\nb.py:9:  foo()\n";
    expect(digestOf("grep", {}, ok(text))).toBe("2 matches");
  });

  it("counts a task list as it stands after the call", () => {
    const list = { tasks: [{ id: "1", status: "done" }, { id: "2", status: "doing" }, { id: "3", status: "todo" }] };
    expect(digestOf("tasks", { done: ["1"] }, ok(list))).toBe("3 tasks, 1 done");
    expect(digestOf("tasks", { tasks: [] }, ok({ tasks: [] }))).toBe("list cleared");
    const settled = { tasks: [{ status: "done" }, { status: "not_done" }, { status: "needs_you" }] };
    expect(digestOf("tasks", {}, ok(settled))).toBe("3 tasks, 1 done, 1 not done, 1 waiting on you");
  });

  it("reads a glob that found nothing", () => {
    expect(digestOf("glob", {}, ok("Nothing under ~/Kith/trials matches **/*.{md,txt}"))).toBe("nothing matches");
  });
});

describe("the row's subject", () => {
  it("reads project paths as relative, home as ~", () => {
    const root = "/Users/saif/Desktop/personal/Asterion";
    expect(shortPath(`${root}/webapp/static/app.js`, root)).toBe("webapp/static/app.js");
    expect(shortPath("/Users/saif/Kith/notes.md", root)).toBe("~/Kith/notes.md");
    const call = describeCall("read_file", { paths: [`${root}/webapp/app.py`] }, root);
    expect(call.subject).toBe("webapp/app.py");
  });

  it("names edit_files' files, which live inside the edits", () => {
    const call = describeCall("edit_files", { edits: [{ path: "/Users/s/p/a.ts" }, { path: "/Users/s/p/a.ts" }, { path: "/Users/s/p/b.ts" }] }, "/Users/s/p");
    expect(call.subject).toBe("a.ts, b.ts");
  });

  it("says browser commands in words, not as a function name", () => {
    const call = describeCall("plugin__browser__open", { url: "http://localhost:5173/apps" });
    expect(call.verb).toBe("opened");
    expect(call.subject).toBe("http://localhost:5173/apps");
    expect(describeCall("plugin__browser__look", {}).verb).toBe("looked at the page");
  });

  it("gives an MCP tool its server as a badge", () => {
    const call = describeCall("mcp__github__create_pr", { title: "Fix it" });
    expect(call.verb).toBe("create pr");
    expect(call.badge).toBe("Github");
    expect(call.verb).not.toContain("mcp");
  });

  it("says a running call in the present tense", () => {
    expect(describeCall("shell", { command: "ls" }).doing).toBe("running");
    expect(describeCall("web_search", { query: "x" }).doing).toBe("searching the web for");
    expect(describeCall("run_tests", {}).doing).toBe("running the tests in");
  });
});

describe("splitting edit_files' diff by file", () => {
  it("makes one section per file and drops the headers", () => {
    const diff = [
      "1 replacement in /p/a.py",
      "--- /p/a.py (before)",
      "+++ /p/a.py (after)",
      "@@ -1,2 +1,2 @@",
      "-x = 1",
      "+x = 2",
      "1 replacement in /p/b.py",
      "--- /p/b.py (before)",
      "+++ /p/b.py (after)",
      "@@ -5 +5 @@",
      "+y",
      "",
    ].join("\n");
    const files = splitDiff(diff);
    expect(files.map((one) => one.path)).toEqual(["/p/a.py", "/p/b.py"]);
    expect(files[0]?.lines).toEqual(["@@ -1,2 +1,2 @@", "-x = 1", "+x = 2"]);
    expect(files[1]?.lines).toEqual(["@@ -5 +5 @@", "+y"]);
  });
});

describe("the built-in browser", () => {
  /* One tool with the act as an argument now. Its rows read exactly as the plugin's did, so a
     transcript that has both — old `plugin__browser__open` calls and new `browser` ones — does
     not change voice halfway down. */
  it("says what it did by act", () => {
    const call = describeCall("browser", { act: "open", url: "http://localhost:5173/apps" });
    expect(call.verb).toBe("opened");
    expect(call.subject).toBe("http://localhost:5173/apps");
    expect(call.group).toBe("web");
    expect(describeCall("browser", { act: "look" }).verb).toBe("looked at the page");
    expect(describeCall("browser", {}).verb).toBe("used the browser");
  });

  it("gives its answers words", () => {
    expect(digestOf("browser", { act: "open" }, ok({ url: "u", title: "Sadeef — AI-native ERP" }))).toBe(
      "Sadeef — AI-native ERP",
    );
    expect(digestOf("browser", { act: "look" }, ok({ width: 1056, height: 660, shot: "/x.png" }))).toBe(
      "screenshot 1056×660",
    );
    expect(digestOf("browser", { act: "press" }, ok({ did: "moved focus to Password" }))).toBe(
      "moved focus to Password",
    );
    expect(digestOf("browser", { act: "scroll" }, ok({ moved: 0 }))).toBe("at the end");
    // By ref, the row would otherwise say only "clicked": the ref is no name for a person.
    expect(digestOf("browser", { act: "click", ref: "e12" }, ok({ clicked: "Send" }))).toBe("Send");
    expect(digestOf("browser", { act: "click", text: "Send" }, ok({ clicked: "Send" }))).toBe("");
    // A second look that saw nothing new, several at once, and a script that ran or stopped.
    expect(digestOf("browser", { act: "look" }, ok({ same: "nothing has changed" }))).toBe("unchanged since the last look");
    expect(digestOf("browser", { act: "look" }, ok({ images: [{ path: "/a" }, { path: "/b" }] }))).toBe("2 pictures");
    expect(digestOf("browser", { act: "script" }, ok({ ran: "7 acts in 2.1s" }))).toBe("7 acts in 2.1s");
    expect(digestOf("browser", { act: "script" }, ok({ ran: "x", failure: 'line 3: expected "Done"' }))).toMatch(/^stopped · line 3/);
    expect(describeCall("browser", { act: "script" }).verb).toBe("drove the browser through a script");
    // A saved check run by its name, all of them, and a page held to the picture kept of it.
    expect(describeCall("browser", { act: "script", name: "Orders" })).toMatchObject({ verb: "ran the check", subject: "Orders" });
    expect(describeCall("browser", { act: "script", all: true }).verb).toBe("ran every saved check");
    expect(describeCall("browser", { act: "script", action: "list" }).verb).toBe("looked at the saved checks");
    expect(digestOf("browser", { act: "script", all: true }, ok({ ran: "1 of 3 checks passed in 9.1s", checks: "…", failure: "one, two" }))).toBe("1 of 3 checks passed in 9.1s");
    expect(digestOf("browser", { act: "look", name: "home" }, ok({ baseline: "same", same: "the same as the picture kept of it" }))).toBe("the same as the picture kept of it");
    expect(digestOf("browser", { act: "look", name: "home" }, ok({ baseline: "different", width: 640, height: 220, note: "0.4% of it differs, all of it in the 9×12 at 309,262: as it was kept, and now" }))).toMatch(/^0\.4% of it differs/);
  });

  it("sees a page that did not load, though the call answered", () => {
    const outcome = outcomeOf("browser", ok({ url: "http://x", failure: "net::ERR_CONNECTION_REFUSED" }));
    expect(outcome.state).toBe("failed");
  });
});

describe("the browser's tabs", () => {
  it("says tab acts in words", () => {
    expect(describeCall("browser", { act: "switch", tab: "t2" })).toMatchObject({ verb: "switched to tab", subject: "t2" });
    expect(describeCall("browser", { act: "close" }).doing).toBe("closing a tab");
    expect(digestOf("browser", { act: "tabs" }, ok({ tabs: ["t1: One — u", "t2 (in front): Two — v"] }))).toBe("2 tabs");
  });
});

describe("a tool that no longer exists", () => {
  // `journal` and `read_journal` were removed, but old transcripts replay their calls forever.
  it("reads as its own name, summarised like any unknown tool, rather than breaking the row", () => {
    expect(describeCall("read_journal", { limit: 10 })).toMatchObject({ verb: "read journal", subject: "" });
    expect(describeCall("journal", { entry: "Shipped the sign-in." })).toMatchObject({ verb: "journal", subject: "" });
    expect(digestOf("read_journal", { limit: 10 }, ok({ items: [], total: 12 }))).toBe("12 items");
    expect(digestOf("journal", { entry: "Shipped the sign-in." }, ok({ id: 709 }))).toBe("");
    expect(outcomeOf("journal", ok({ id: 709 })).state).toBe("done");
  });
});

describe("the file a read names", () => {
  it.each([
    ["server/app.py:120-220", "server/app.py"],
    ["app.py:120-", "app.py"],
    ["app.py:120", "app.py"],
    ["app.py", "app.py"],
    ["notes: 12", "notes: 12"],
  ])("%s", (path, file) => {
    expect(fileOf(path)).toBe(file);
  });
});
