/**
 * The tool a merged call used to be.
 *
 * On 2026-12-06 whole families of tools became one tool each, with an `action` argument:
 * `check_process` is `process` with `action: "check"`, `recall` is `memory` with
 * `action: "recall"`. The server runs the old handler unchanged, so the result is byte-for-byte
 * the old tool's, and only the name and the `action` say which it was.
 *
 * The same day a second round folded tools into ones that already did their job: `glob`, `grep`
 * and `symbols` became `search`; `run_tests` and `check_code` became `check`; `design_system`,
 * `find_icons` and `show_canvas` became `design`; `start_agents` became `agents` with
 * `action: "start"` (its list now `new`); and `process` became `shell` itself — a `shell` call with `background` starts
 * one, with only a `name` follows it, with `stop` ends it. That last one has no `action`: the
 * arguments say which it was, as `_shell_mode` in `server/kith/tools/computer.py` reads them.
 * (`changes`, `commit` and `publish` went with nothing to read back — they are git commands now.)
 * Renaming a symbol went to `search` that morning, was never used there, and moved on to
 * `edit_files` with a `rename` object — read back by its arguments too.
 *
 * On 2026-12-20 designs moved onto titled canvases, and `design` lost `show`. Every old way of
 * showing files — `show_canvas`, `show_board`, `design` show — now runs as `canvas` open with
 * `files` (a temporary canvas of them), whose result still carries `shown`, `board` and
 * `designs`. So that call reads back as `show_canvas`, with the view's title as its `note`, and
 * `design` show (which transcripts hold) keeps reading as it always did.
 *
 * Every phrase, digest and card in the interface is keyed on the old names, and old transcripts
 * hold them forever. So rather than teach each of those tables a second spelling, a new-style
 * call is read back here as the old call it replaced — name, and arguments as the old tool spelled
 * them — and everything downstream draws exactly what it always drew.
 *
 * The inverse of the merge's entries in `server/kith/tools/aliases.py` (`RETIRED`), with the
 * defaults from `server/kith/tools/actions.py` (`DEFAULTS`). This morning's first-round spellings
 * (`symbols`, `process`, `design_system`, `agents` stop with `agents`) stay: transcripts hold them.
 */

type Args = Record<string, unknown>;
type Call = { name: string; args: Args };

interface Family {
  /** The action a call runs when it names none. Absent where `action` is required. */
  fallback?: string;
  /** Each action, and the tool it used to be. */
  actions: Record<string, string>;
  /** Arguments that changed name in the merge, per action: the new name → the old one. */
  renamed?: Record<string, Record<string, string>>;
  /** Where an action's old call differs by more than names: the old call, from the new one's
   *  arguments as they stand after `renamed` (and without `action`). */
  reshaped?: Record<string, (args: Args) => Call>;
}

/** A list argument as its strings: the server takes a bare string for a list of one. */
const strings = (value: unknown): string[] =>
  (Array.isArray(value) ? value : [value]).filter((one): one is string => typeof one === "string" && one.trim() !== "");

/** `args` with one key swapped for another in its place, or dropped where `to` is undefined. */
function swap(args: Args, from: string, to?: [string, unknown]): Args {
  return Object.fromEntries(
    Object.entries(args).flatMap(([key, value]) => (key !== from ? [[key, value]] : to ? [to] : [])),
  );
}

/** `search` + `files`. With patterns it was `glob`, which took one `pattern` — so one stays a
 *  string, and several stay a list under that name rather than losing all but the first (the row
 *  names a list, and the arguments panel prints it). With none it listed a folder: `list_files`. */
function filesCall(args: Args): Call {
  const patterns = strings(args.patterns);
  if (!patterns.length) return { name: "list_files", args: swap(args, "patterns") };
  return { name: "glob", args: swap(args, "patterns", ["pattern", patterns.length === 1 ? patterns[0] : patterns]) };
}

const MERGED: Record<string, Family> = {
  memory: { actions: { remember: "remember", recall: "recall", forget: "forget", set_level: "set_memory_level" } },
  schedule: { fallback: "set", actions: { set: "schedule", list: "list_schedules", cancel: "cancel_schedule" } },
  project: { actions: { create: "create_project", list: "list_projects", update: "update_project" } },
  symbols: {
    fallback: "find",
    actions: { find: "find_symbol", rename: "rename_symbol", install: "install_language_support" },
    // `rename_symbol` called the symbol `symbol`; `symbols` calls it `name` for every action.
    renamed: { rename: { name: "symbol" } },
  },
  // `search` has no default: the server requires an action, as it does for `check` and `design`.
  // Its `rename` is gone (it is `edit_files` with `rename` now) and stays for this morning's calls.
  search: {
    actions: { files: "glob", text: "grep", definitions: "find_symbol", rename: "rename_symbol" },
    renamed: { rename: { name: "symbol" } },
    reshaped: { files: filesCall },
  },
  check: { actions: { tests: "run_tests", code: "check_code" } },
  agents: {
    actions: {
      start: "start_agents",
      message: "message_agents",
      wait: "wait_for_agents",
      stop: "stop_agents",
      close: "close_agents",
    },
    // Since the second round `start` takes its list as `new`, and `stop` and `close` name the
    // agents in `names` — `agents` alone was mistaken for one by the other. The old tools, and
    // this morning's calls, said `agents` for all three, which still passes through as it was.
    renamed: { start: { new: "agents" }, stop: { names: "agents" }, close: { names: "agents" } },
  },
  process: { actions: { start: "start_process", check: "check_process", stop: "stop_process" } },
  design_system: { fallback: "read", actions: { read: "read_design_system", update: "update_design_system" } },
  // `show` left `design` on 2026-12-20; kept, because transcripts hold it.
  design: {
    actions: { read: "read_design_system", update: "update_design_system", icons: "find_icons", show: "show_canvas" },
  },
};

/** The name the server gives a background command that was not given one (`_name_for`). */
function nameFor(command: string): string {
  const words = command.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return words.slice(0, 24).replace(/-+$/, "") || "job";
}

/**
 * `shell` as the process tool it absorbed, read from its arguments as the server reads them:
 * `stop` ends one, a command with `background` starts one, and no command at all follows one —
 * the one `name` names, or with no name every one running, as `process` check did. A plain
 * command is `shell` still. (A call's arguments arrive whole — the adapter makes a tool part only
 * from a finished `tool_call` — so an empty one is a real follow, not one still streaming.)
 */
function shellCall(args: Args): Call | null {
  const command = String(args.command ?? "").trim();
  const name = String(args.name ?? "").trim();
  const flags = (one: Args) => swap(swap(one, "stop"), "background");
  if (args.stop) return { name: "stop_process", args: flags(swap(args, "command")) };
  if (!command && args.input) return { name: "type_in_terminal", args: flags(swap(args, "command")) };
  if (!command) return { name: "check_process", args: flags(swap(args, "command")) };
  if (args.background) {
    return { name: "start_process", args: flags(name ? args : { ...args, name: nameFor(command) }) };
  }
  return null;
}

/**
 * `edit_files` with a `rename` object renames a symbol at every use, which was `rename_symbol`:
 * that object's arguments, with the symbol under its old name, `symbol`. As the server reads it,
 * the object wins over any `edits` beside it; without one it is an ordinary edit.
 */
function editFilesCall(args: Args): Call | null {
  const rename = args.rename;
  if (!rename || typeof rename !== "object" || Array.isArray(rename)) return null;
  const given = rename as Args;
  return { name: "rename_symbol", args: swap(given, "name", ["symbol", given.name]) };
}

/**
 * `canvas` open with `files` is the old show call — `show_canvas` with its files and, as `note`,
 * the title the view was given. Open by title (a saved canvas) and every other action are `canvas`.
 */
function canvasCall(args: Args): Call | null {
  if (String(args.action ?? "").trim() !== "open" || !strings(args.files).length) return null;
  const { files, title } = args;
  return { name: "show_canvas", args: typeof title === "string" && title ? { files, note: title } : { files } };
}

/** Tools whose old self is told by their arguments, not by an `action`. */
const MODES: Record<string, (args: Args) => Call | null> = {
  shell: shellCall,
  edit_files: editFilesCall,
  canvas: canvasCall,
};

/**
 * A call as the tool it used to be: `("process", {action: "check", name: "dev"})` is
 * `("check_process", {name: "dev"})`, and `("shell", {name: "dev"})` is the same call.
 *
 * Anything else comes back as it was — a tool that was never merged, and a merged tool whose
 * action is missing (where it has no default) or unknown, which then reads by its own entry.
 */
export function legacyCall(name: string, args?: Readonly<Args>): Call {
  const sent = args ?? {};
  const moded = MODES[name]?.(sent);
  if (moded) return moded;
  const family = MERGED[name];
  if (!family) return { name, args: sent };
  // As the server picks it: an empty or missing action is the default one.
  const action = String(sent.action ?? "").trim() || family.fallback || "";
  const was = family.actions[action];
  if (!was) return { name, args: sent };
  const renamed = family.renamed?.[action] ?? {};
  // In order, so a field the panel shows sits where the old call had it.
  const old = Object.fromEntries(
    Object.entries(sent)
      .filter(([key]) => key !== "action")
      .map(([key, value]) => [renamed[key] ?? key, value]),
  );
  return family.reshaped?.[action]?.(old) ?? { name: was, args: old };
}

/** Just the name half of `legacyCall`, for a comparison or a count. */
export function legacyName(name: string, args?: Readonly<Args>): string {
  return legacyCall(name, args).name;
}
