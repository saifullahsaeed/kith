"""Working on the machine: files, search, and the shell."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from kith.domain.tooling import file_and_lines, many
from kith.engine.run import processes as process_service
from kith.engine.run.terminals import AT_THE_PROMPT, Terminal, TerminalError, terminals
from kith.infra import workspace as sandbox
from kith.infra.workspace import base as limits
from kith.kernel import session_context
from kith.tools import actions, output
from kith.tools.params import BOOL, INT, LIST_STR, STR
from kith.tools.registry import tool


def _shell(command: str) -> dict:
    """Run it, and say something if the command was carrying a credential.

    A remark rather than a refusal. Putting a key in a command is sometimes the only way to do
    a thing once, and a gate here would be one more thing to work around — but 136 commands in
    one conversation each carried the same Odoo key, and every one of them is now in a
    transcript on disk. The note points at the fix, which is to write the connection to a file
    once instead of retyping it.

    Said after the command has already run, for the same reason the post-edit note is: this is
    an observation about what happened, and it must not turn a working command into a failure.

    The command may outlive the wait (`may_keep_running`). Then it is put in the background
    rather than stopped, and the result says where to follow it. ``running`` is read with
    `getattr` because the result is sometimes a stand-in with only the two fields every
    `run_command` result has.
    """
    from kith.domain import secrets
    from kith.services import tested
    from kith.tools import browser

    begun = tested.begin(command)
    if begun.stop:
        return {"error": begun.stop}
    with sandbox.shell.may_keep_running():
        result = sandbox.run_command(command)
    running = getattr(result, "running", None)
    if running is not None:
        out = _handed_over(command, running, result.output)
        begun.left_running(out["process"])
    else:
        out = {"exitCode": result.exit_code, **_shown(result.output, result.exit_code)}
        begun.ended(result.exit_code, result.output)
    remarks = [secrets.ADVICE if secrets.carries_a_secret(command) else "", browser.instead_of(command)]
    if any(remarks):
        out["note"] = " ".join(filter(None, remarks))
    return out


def _shown(text: str, exit_code: int | None) -> dict:
    """``{"output": …}`` under the one size rule (`tools.output`), plus ``outputFile`` when the
    whole of it had to be saved.

    Fitted here as well as in `run_tool` for the one thing only this tool adds: ``outputFile``,
    which the interface's command card links to. The second fitting is a no-op.
    """
    shown, saved = output.fit_text(text, "shell")
    return {"output": shown, "outputFile": saved} if saved else {"output": shown}


def _handed_over(command: str, running: limits.StillRunning, so_far: str) -> dict:
    """The result for a command still running at the wait: in the background, and how to follow it.

    No ``exitCode``: there is none yet, and any number here would be read as one.
    """
    name = _adopt(command, running)
    seconds = int(time.time() - running.started)
    # What it printed before the wait, under the same rule — its whole log is already a file.
    shown = so_far
    if len(so_far) > output.INLINE_CHARS:
        shown = limits._head_and_tail(
            so_far, output._HEAD, output._TAIL, f"the whole output is in {running.log}"
        )
    shown += (
        f"\n\n[Still running after {seconds}s, so it was moved to the background as `{name}` "
        f"instead of being stopped. Nothing was lost and nothing needs running again. "
        f"`shell` with name '{name}' (and `wait`) waits for it and shows what it prints from "
        f"here; `shell` with name '{name}' and `stop` stops it. If you end the turn instead, it "
        f"reports back here when it finishes.]"
    )
    return {"running": True, "process": name, "outputFile": str(running.log), "output": shown}


def _adopt(command: str, running: limits.StillRunning) -> str:
    """Put a command the shell left running into the background-process registry. Returns its name.

    From then on it is the same as one started in the background: `shell` with its name reads what
    it prints after what was already shown, `stop` ends its whole group, it is listed for this
    conversation alone, and when it ends the conversation is told.
    """
    name = f"shell-{running.process.pid}"
    try:
        pgid = os.getpgid(running.process.pid)
    except OSError:
        pgid = running.process.pid  # its own group's leader, by `start_new_session`
    process_service.processes.adopt(
        process_service.Background(
            name=name,
            command=command,
            cwd=running.cwd,
            process=running.process,
            log=running.log,
            started=running.started,
            pgid=pgid,
            read_to=running.read_to,
            conversation_id=session_context.current(),
        )
    )
    return name


@tool(
    "shell",
    (
        "Run a shell command on your person's computer, from your own folder. Returns combined "
        "stdout/stderr and the exit code. Their shell, their PATH, their installed programs — so "
        "build and run things, use the tools already there, poke around. You are NOT root and "
        "this is not a private box: anything destructive, and anything outside your folder, needs "
        "their yes and will be refused until they give it. To delete something use delete_file, "
        "not `rm` — it goes to the Trash and `rm` cannot be undone by anyone. Up to 50 KB of "
        "output comes back whole, failed or not; past that, its start and end and the path of a "
        "file holding all of it. It waits up to three minutes; a command still going then moves "
        "to the background instead of being stopped, and you get its name.\n\nLONG-RUNNING "
        "COMMANDS — dev servers, watchers, builds that take minutes: pass `background` with a "
        "`name`. It returns at once; when it exits, its exit code and last output come back to "
        "you on their own — never poll. `name` with no command reads what it printed since you "
        "last looked (no name lists all; `wait` blocks until it finishes). `name` with `stop` "
        "ends it and what it started. Leave a server your person is using running, and say where "
        "it is. Test suites go to `check` tests. `nohup … &` is refused here. Nothing can answer a prompt either, so "
        "pass the flag that avoids the question (`-y`, `--yes`, `--no-input`) rather than hoping. "
        "\n\nA TERMINAL — for what has to be answered, or has to stay open between commands: an SSH "
        "session, a REPL, a login. `name` with `input` types a line into it and returns what it "
        "printed, opening it the first time; `^C` sends the key. Your person sees it and can type "
        "in it too: leave passwords and codes for them to enter there. Their own terminals are "
        "private to them. "
        "\n\nWRITE A SCRIPT INSTEAD OF PIPING ONE IN, whenever you will do the same kind of thing "
        "twice, or anything that CHANGES a live system — a database, an accounting system, "
        "someone's account. Put it in `.kith/scratch/` and run it by name: a heredoc runs the "
        "moment you send it, so there is nothing to read first and nothing to run again, while a "
        "file can be checked, fixed and shown to them. Put credentials in that file once and "
        "import it, rather than writing the key into the record on every command."
    ),
    {
        "command": {**STR, "description": "The shell command to run."},
        "background": {
            **BOOL,
            "description": "Start it in the background and return at once. Give it a `name`.",
        },
        "name": {
            **STR,
            "description": "A background command's short name, e.g. 'dev-server'. Alone: what it printed since you last looked.",
        },
        "wait": {
            **INT,
            "description": "With `name` alone or with `input`: seconds to wait for it to finish first, up to 300.",
        },
        "input": {
            **STR,
            "description": "With `name`: a line to type into that terminal, sent with Return.",
        },
        "stop": {**BOOL, "description": "With `name`: end it and everything it started."},
    },
    required=(),
)
def shell(path: Path, args: dict):
    """One tool for a command, however long it runs.

    `process` was a second tool for the same thing — a command, given a name — and the line
    between them was a guess made *before* running: will this end in three minutes? When the
    guess was wrong the shell already handed the command to the background registry (`_adopt`),
    so the registry, the panel that reads it, and the report when it ends were always the same
    either way. The flag says up front what the hand-over decided afterwards. Following a named
    one and stopping it are the same registry's `check` and `stop`, so the group kill and the
    "since you last looked" read stay exactly what they were.

    A terminal is the third thing a name can mean: a shell that is typed into (`terminals`).
    """
    from kith.tools import code

    command = str(args.get("command") or "").strip()
    name = str(args.get("name") or "").strip()
    typed = str(args.get("input") or "")
    if typed and not command and not args.get("stop"):
        return _type(name, typed, args.get("wait"))
    held = _terminal(name)
    if held is not None and not command:
        if args.get("stop"):
            terminals.close(held)
            return {"stopped": held.name, "note": "the terminal is closed"}
        _wait_in(held, args.get("wait"))
        return terminals.look(held)
    if held is not None and held.open and args.get("background"):
        return {"error": f"`{held.name}` is a terminal you have open. Give this another name."}
    if args.get("stop"):
        if not name:
            return {"error": "Say which one to stop: its `name`."}
        return code.stop_process(path, {"name": name})
    if command and args.get("background"):
        return code.start_process(path, {"command": command, "name": name or _name_for(command)})
    if command:
        return _shell(command)
    listed: dict = code.check_process(path, {"name": name, "wait": args.get("wait")})
    his = [one for one in terminals.of(session_context.current()) if one.his]
    if name or not his:
        return listed
    return {**listed, "terminals": [{"name": one.name, "alive": one.open, "busy": one.busy} for one in his]}


def _terminal(name: str) -> Terminal | None:
    """The terminal he opened in this conversation under that name."""
    if not name:
        return None
    try:
        return terminals.his(process_service._clean_name(name), session_context.current())
    except process_service.ProcessError:
        return None


def _type(name: str, text: str, wait: object) -> dict:
    from kith.domain import secrets
    from kith.services import tested

    if not name:
        return {"error": "Say which terminal: its `name`. A new name opens a new one."}
    chat = session_context.current()
    held = _terminal(name)
    begun = tested.begin(text, Path(held.cwd) if held is not None else None)
    if begun.stop:
        return {"error": begun.stop}
    try:
        name = process_service._clean_name(name)
        running = process_service.processes.mine(chat) if chat else []
        if any(one.name == name and one.running for one in running):
            return {
                "error": f"`{name}` was started with `background`, which has nowhere to type. Stop it and "
                "run it again in a terminal, with `input`, if it has to be answered."
            }
        answer = terminals.enter(chat, name, text, _seconds(wait))
    except (TerminalError, process_service.ProcessError) as exc:
        return {"error": str(exc)}
    if answer.get("note") == AT_THE_PROMPT:
        begun.ended(None, answer["output"])  # a terminal gives no exit code, only what was printed
    else:
        begun.left_running("")
    answer |= _shown(answer["output"], None)
    if secrets.carries_a_secret(text):
        answer["remark"] = secrets.ADVICE
    return answer


def _seconds(wait: object) -> float | None:
    """`wait` as a number of seconds, None when it was not given."""
    try:
        return min(300.0, float(str(wait))) if wait else None
    except ValueError:
        return None


def _wait_in(held: Terminal, wait: object) -> None:
    """Sit until what is running in a terminal has finished, if asked to."""
    terminals.wait_for_prompt(held, _seconds(wait) or 0.0)


def _name_for(command: str) -> str:
    """A handle for a background command that was not given one: its first words, slugged."""
    words = re.sub(r"[^a-z0-9]+", "-", command.lower()).strip("-")
    return words[:24].rstrip("-") or "job"


def _shell_mode(args: dict) -> str:
    if args.get("stop"):
        return "stop"
    if str(args.get("command") or "").strip():
        return "background" if args.get("background") else ""
    return "input" if args.get("input") else "follow"


actions.MODES["shell"] = _shell_mode


@tool(
    "read_file",
    (
        "Read files from your computer (relative paths are under your own folder). `paths` is a "
        "LIST — when you know you need four files, ask for all four here rather than calling this "
        "four times: it is one round instead of four, at the same cost in tokens. Output is "
        "line-numbered. A screenshot or image is shown to you as a picture instead, so you can "
        "judge what you actually made. For anything big, don't read it whole — pass `symbol` to "
        "get one function or class by name, or `search` for the lines you want and put them in the "
        "path: `['app.py:120-220', 'models.py:40-90']` is two parts of two files in one round. "
        "`offset`/`limit` window every file that names no lines of its own. `symbol` needs a "
        "single path — a name can be defined in several files and there would be no right "
        "answer. A read without a range returns up to 2,000 lines (about 40 KB) and tells "
        "you if there's more. The first file you open under a folder with a CLAUDE.md or "
        "AGENTS.md — there or in any folder above it, up to the repository's top — brings those "
        "rules with it, so you never need to go and read them yourself."
    ),
    {
        "paths": {
            **LIST_STR,
            "description": (
                "The files to read. Ask for every one you already know you need. Add lines to read "
                "part of one: 'app.py:120-220', or 'app.py:120-' to its end."
            ),
        },
        "symbol": {
            **STR,
            "description": (
                "Read just this definition — 'server_for', or 'Manager.server_for' when "
                "several classes have one by that name. You do not need to know where it is, "
                "and it gets you the whole thing rather than a window that might stop "
                "halfway. If you also pass offset/limit they are used only if the name is not "
                "found."
            ),
        },
        "offset": {**INT, "description": "1-based line to start at (optional)."},
        "limit": {**INT, "description": "How many lines to return (optional; default 2,000)."},
    },
    required=("paths",),
)
def read_file(path: Path, args: dict):
    return _with_rules(path, _read(args), [_part(one, args)[0] for one in many(args, "paths", "path")])


def _part(wanted: str, args: dict) -> tuple[str, int | None, int | None]:
    """The file one path names and the lines of it to read: its own, or the call's."""
    name, offset, limit = file_and_lines(wanted)
    if offset is None or Path(sandbox.resolve(wanted)).exists():  # a file really called `log:12`
        return wanted, args.get("offset"), args.get("limit")
    return name, offset, limit


def _read(args: dict):
    wanted_all = many(args, "paths", "path")
    if not wanted_all:
        return {"error": "Nothing to read — `paths` is a list of files to open."}
    if len(wanted_all) > 1:
        return _read_several(wanted_all, args)
    wanted, offset, limit = _part(wanted_all[0], args)
    # A screenshot asked for by name should be looked at, not decoded as text. He was taking
    # Playwright captures at 1440 and 390 all day and never seeing one of them, because this
    # function read bytes as UTF-8 and reported "not text". Routed rather than given a separate
    # tool name so "read the screenshot" simply works.
    if Path(str(wanted)).suffix.lower() in sandbox._IMAGE_SUFFIXES:
        from kith.config import model_capabilities

        if not model_capabilities().get("images"):
            return {
                "path": str(wanted),
                "note": "That is an image and this model cannot see images. Check it another "
                "way — its dimensions, or the DOM you rendered it from.",
            }
        return sandbox.read_image(str(wanted))
    symbol = str(args.get("symbol") or "").strip()
    if symbol:
        return _read_symbol(wanted, symbol, offset, limit)
    return sandbox.read_file(wanted, offset, limit)


def _read_several(wanted: list[str], args: dict):
    """Several files as one result, each under its own heading.

    One string rather than a list of them, because that is what the single-file case already
    returns and every reader of a `read_file` result — the model, the transcript, the code
    block in the interface — already knows that shape. A second shape for the same tool would
    mean each of them growing a branch.

    ``offset`` and ``limit`` are applied to **each** file that does not name its own lines
    (`file_and_lines`). All three used to be refused here on
    the grounds that a window into one file cannot mean four, and that was over-cautious for two
    of them: "lines 1 to 120 of each of these" is exactly what someone means by it, and it is
    the natural thing to try — which is what happened, and it cost a whole round at a hundred
    and twenty thousand tokens to be told no. The description made that worse by promising they
    "only apply when you ask for one", which reads as *ignored*, not *rejected*.

    ``symbol`` is still refused, and the difference is real rather than a compromise. A window
    is a position and means the same thing in every file; a symbol is a *name*, and a name that
    exists in three of the four has no single answer — returning the first one found is wrong in
    the way the old comment described, a correct-looking answer to a question nobody asked. Ask
    for the one file you want it from, or grep for where it is.
    """
    symbol = str(args.get("symbol") or "").strip()
    if symbol:
        return {
            "error": (
                f"`symbol` finds one definition by name and you asked for {len(wanted)} files — "
                f"if `{symbol}` is defined in more than one of them, any answer I gave would look "
                "right and be arbitrary. Ask for the file you want it from, or grep for it. "
                "`offset`/`limit` do work across several: they window each file."
            )
        }
    blocks = []
    pictures = []
    for one in wanted:
        try:
            body = _read({"paths": [one], "offset": args.get("offset"), "limit": args.get("limit")})
        except Exception as exc:  # a bad path in a batch must not lose the good ones
            body = f"{type(exc).__name__}: {exc}"
        if isinstance(body, dict):
            # An image, or a per-file refusal.
            #
            # The image used to be flattened to its `note` here — "Look at the image below and
            # describe what you actually see" — and the data URI thrown away with the dict. So
            # the note was the only thing that survived, there was no image below it, and three
            # screenshots read in one call arrived as three copies of that sentence. He said so
            # himself, in the middle of a UI review: "the screenshots are saved but I need to
            # actually view them as images".
            #
            # It is the same bug `agent_loop._image_from` was written to fix for a single file,
            # reintroduced by the batch path — and `35-how-you-spend-a-round.md` tells him to
            # batch, so the persona routes him straight into it. Pictures come out here and
            # travel as real image parts; the text keeps a line saying one was in the batch.
            if _is_data_uri(body.get("image")):
                pictures.append({"path": one, "bytes": body.get("bytes"), "image": body["image"]})
                body = str(body.get("note") or "(an image, shown to you as a picture)")
            else:
                body = str(body.get("note") or body.get("error") or body)
        blocks.append(f"===== {one} =====\n{body}")
    text = "\n\n".join(blocks)
    # A plain string when there is nothing to look at, so every batch that reads code is shaped
    # exactly as it was before this.
    return {"text": text, "images": pictures} if pictures else text


def _with_rules(path: Path, result, wanted: list[str]):
    """``result`` with the rules of the folders ``wanted`` is in, if this work has not seen them,
    and with how a screen is built here, if one of them is the first screen it has opened.

    See `services/instructions` and `services/design_guide` for what and how often. A refusal goes
    back untouched: a read that failed has shown nothing, and the rules arrive with the next one
    that works.
    """
    if isinstance(result, dict) and result.get("error"):
        return result
    from kith.services import design_guide, instructions

    rules = instructions.attach(path, wanted)
    rules = "\n\n".join(filter(None, (rules, design_guide.attach(path, wanted, rules))))
    if not rules:
        return result
    if isinstance(result, str):
        return f"{result}\n\n{rules}"
    if isinstance(result, dict) and isinstance(result.get("text"), str):
        return {**result, "text": f"{result['text']}\n\n{rules}"}
    if isinstance(result, dict):
        return {**result, "rules": rules}
    return result


def _with_page(result, wanted: list[str], began: float):
    """``result`` with what the app open in the browser did with this edit, when it did anything.

    The edit is the cause and the page is the effect, so the effect is said on the cause's answer
    rather than left for a reload, a read and a look to find out — see `browser.after_edit`. Said
    nothing for an edit that failed, a file no page is built from, or a tab that is not an app
    served from this machine.
    """
    if isinstance(result, dict) and result.get("error"):
        return result
    from kith.tools import browser

    said = browser.after_edit(wanted, began)
    if not said:
        return result
    if isinstance(result, str):
        return f"{result}\n\n{said}"
    if isinstance(result, dict):
        return {**result, "page": said}
    return result


def _is_data_uri(value) -> bool:
    return isinstance(value, str) and value.startswith("data:image/")


def _read_symbol(wanted: str, symbol: str, offset=None, limit=None) -> str:
    """One definition, read through the same reader as everything else.

    `locate` answers *where*, and `read_file` does the reading — so the permission check, the
    numbering, the output budget and the "there is more, ask with offset=" sentence are the
    ones already in use rather than a second set of them here.

    The header exists because a window with no context is disorienting: a method arriving as
    lines 180-210 of a file whose length he does not know could be most of it or a rounding
    error, and that changes whether reading the rest is worth a round.

    **`offset`/`limit` are a fallback, and used to be ignored.** Watched across 1,286 tool
    calls of real work: he passed a line range alongside the name on *all seventy-four* symbol
    reads, having worked one out from an outline first. That is not redundancy, it is hedging —
    and the hedge was worth honouring, because the four names that missed returned a refusal
    when he had already handed us a usable second answer.

    It is also evidence for the feature rather than against it. Asked for `ConnectionCard` he
    guessed lines 95-260; the definition is 101-361. His window would have stopped a hundred
    lines into a component, and silently — which is the failure the name exists to prevent.
    """
    from kith.engine.code import excerpt, outline
    from kith.infra import permissions
    from kith.infra import workspace as sandbox

    target = Path(sandbox.resolve(wanted))
    permissions.require_path("read", target, sandbox.root())
    try:
        span = excerpt.locate(target, symbol)
    except (excerpt.ExcerptError, outline.OutlineError) as exc:
        # Every one of these messages names what to do instead — the definitions that do
        # exist, the ones that matched, or "grep it" — so it is kept whether or not there is
        # a window to fall back to.
        if offset is None and limit is None:
            return str(exc)
        window = sandbox.read_file(wanted, offset, limit)
        return f"{exc}\n\nReading the lines you asked for instead:\n{window}"
    body = sandbox.read_file(wanted, span.line, span.count)
    return f"{span.qualified} — {span.kind}, lines {span.line}-{span.end_line} of {span.of_lines}\n{body}"


@tool(
    "write_file",
    (
        "Write (or overwrite) a file on your computer, creating parent folders as needed. For a "
        "file that already exists, use edit_files instead: rewriting a whole file to alter one "
        "line costs you the file again in output, silently loses anything you did not retype, and "
        "flattens its formatting a little more each time."
    ),
    {"path": STR, "content": STR},
    required=("path", "content"),
)
def write_file(path: Path, args: dict):
    began = time.time()
    written = _reporting_lost_definitions(
        args["path"], lambda: sandbox.write_file(args["path"], args.get("content") or "")
    )
    return _with_page(_with_rules(path, written, [args["path"]]), [args["path"]], began)


def _reporting_lost_definitions(wanted: str | list[str], write):
    """Run a write, and say so if it removed definitions that were there before.

    Wired here rather than in `infra/workspace/files.py` because it cannot be wired there:
    `infra` is rank 2 and `engine` is rank 3, so the writer is *below* the parser and may not
    import it. That is the layering doing its job — the reader and writer of files stay free of
    anything that understands code, and the adapter above, which is allowed to know about both,
    joins them.

    Failure here is swallowed on purpose. This is a remark about a write that already
    succeeded, and a parser problem must not turn a good edit into a failed tool call.

    It runs on every write, so the cost was measured rather than assumed: about 2.5ms per edit
    on a 1,200-line Python file — one extra read and two parses — and nothing at all for a file
    that is not source, which `readable` rejects before parsing anything. Against a tool call
    inside a network round trip, that is not a number worth optimising.

    **Takes several paths because a batch is now the only way to edit.** When `edit_file` was
    its own tool this watched one file and `edit_files` watched none, so the check that catches
    "your `old` swallowed the three functions below it" was the one thing you lost by editing
    two files instead of one. The plural is the same walk, once per distinct path, and a dict
    result carries the remark in `note` rather than glued onto a string.
    """
    from kith.engine.code import verify

    paths = [wanted] if isinstance(wanted, str) else list(dict.fromkeys(wanted))
    before: dict[Path, tuple] = {}
    for one in paths:
        try:
            target = Path(sandbox.resolve(one))
            was = verify.readable(target)
        except Exception:
            continue
        if was is not None:
            before[target] = was

    result = write()

    gone: list[str] = []
    for target, was in before.items():
        try:
            now = verify.readable(target)
            if now is None:
                continue
            gone.extend(verify.lost(was[0], now[0], was[1]))
        except Exception:
            continue
    if not gone:
        return result

    shown = ", ".join(gone[:8]) + (f", … and {len(gone) - 8} more" if len(gone) > 8 else "")
    remark = f"[this removed {len(gone)} definition(s): {shown} — intended?]"
    if isinstance(result, str):
        return f"{result}\n\n{remark}"
    if isinstance(result, dict):
        return {**result, "note": " ".join(filter(None, (result.get("note"), remark)))}
    return result


#: The fields one edit is made of, shared by the batch's items and by the single-edit
#: shorthand beside it so the two cannot describe different rules.
_EDIT = {
    "path": STR,
    "old": {**STR, "description": "The exact text to replace, copied verbatim."},
    "new": {**STR, "description": "What to put in its place."},
    "replace_all": {
        "type": "boolean",
        "description": "Replace every occurrence in that file instead of failing on ambiguity.",
    },
}


@tool(
    "edit_files",
    (
        "Change files by replacing exact pieces of text — one edit or twenty, in one call. `old` "
        "must appear EXACTLY once in its file, whitespace and indentation included: copy it "
        "verbatim from a read you did THIS turn, not from memory. If it appears more than once "
        "you are told how many, and you either include surrounding lines to pin down the one you "
        "mean or pass replace_all. All or nothing — a batch that fails leaves every file "
        "untouched and names the edit that was wrong. Edits to the same file apply in the order "
        "given, so a later one can build on an earlier one. You get back a combined diff: read "
        "it, that is how you check you changed what you intended.\n\nTo RENAME a function, class "
        "or method, pass `rename` instead of editing each use: it changes the name at every real "
        "use, across files, and leaves the same word in comments and strings alone (needs a "
        "language server)."
    ),
    {
        "rename": {
            "type": "object",
            "description": "Instead of `edits`: {path: the file it is defined in, name, new_name, near_line?}.",
            "properties": {
                "path": {"type": "string"},
                "name": {"type": "string"},
                "new_name": {"type": "string"},
                "near_line": {"type": "integer"},
            },
            "required": ["path", "name", "new_name"],
        },
        "edits": {
            "type": "array",
            "description": "The edits to apply, in order.",
            "items": {
                "type": "object",
                "properties": dict(_EDIT),
                "required": ["path", "old", "new"],
            },
        },
    },
    required=(),
)
def edit_files(path: Path, args: dict):
    """One tool for one edit and for twenty, and it accepts either shape.

    There were two tools here, `edit_file` and `edit_files`, and the second was the first with
    a list around it. That is a parameter, not a capability: the model paid two schemas for it,
    had to choose between them every time it changed a file, and the choice carried a real
    trap — `edit_file` reported definitions its edit had swallowed and `edit_files` did not, so
    the safer tool was the one that could only do the smaller job.

    **The single-edit shape is accepted but not advertised, and that split is deliberate.**
    `path`/`old`/`new` at the top level is what a call to the retired `edit_file` arrives as
    once `aliases.RETIRED` has translated it, so the handler has to understand it. Declaring it
    in the schema as well would mean carrying the four fields twice — once inside `edits.items`
    and once beside it — to describe a shape nothing is ever shown. That duplication was the
    whole of the merge's token saving, spent on a second way to say the same thing.
    """
    if isinstance(args.get("rename"), dict):
        # Measured 2026-12-06: offered as `search` rename it was used 0 times in 15; the model
        # reached for this tool instead, because renaming is changing files.
        from kith.tools import semantics

        return semantics._rename(path, args["rename"])
    raw = args.get("edits")
    if raw is None and args.get("path"):
        raw = [{key: args[key] for key in _EDIT if key in args}]
    if not isinstance(raw, list):
        return {"error": "pass `edits` as a list of {path, old, new}, or path/old/new for one"}
    edits = [one for one in raw if isinstance(one, dict)]
    if not edits:
        return {"error": "no edits given — pass at least one {path, old, new}"}

    # A `path` beside the edits is the default for any edit that does not name its own, and
    # this was the most expensive missing line in the tool surface.
    #
    # Measured over 120 transcripts: `edit_files` is the second most-used tool at 2,392 calls
    # and 682 of them failed — 29% — of which 566 were the single message "edit N has no path".
    # Most of those calls carried a perfectly good path at the top level:
    # `{"path": "app/rag/store.py", "edits": [{"old": …, "new": …}]}`, which is how anyone would
    # say "edit this file, here are the changes" and is exactly the shape the retired
    # `edit_file` taught. The fallback above only consulted `path` when `edits` was *absent*, so
    # sending both — the natural thing — ignored it and refused the batch.
    #
    # An explicit path on an entry always wins: a batch spanning two files where only one entry
    # names itself is precisely the case where inheriting over the top would write to the wrong
    # file. And an edit with no path anywhere is still refused, because there is nothing to
    # infer from and guessing which file to write to is worth failing a round over.
    fallback = str(args.get("path") or "").strip()
    if fallback:
        edits = [{**one, "path": one.get("path") or fallback} for one in edits]
    edited = [str(one.get("path") or "") for one in edits]
    began = time.time()
    changed = _reporting_lost_definitions(edited, lambda: sandbox.edit_files(edits))
    return _with_page(_with_rules(path, changed, edited), edited, began)


@tool(
    "delete_file",
    (
        "Put a file or folder in the Trash. Use this rather than `rm` in the shell — it goes to "
        "the Trash, so your person can get it back if you were wrong about which one they meant, "
        "and `rm` cannot be undone by anyone."
    ),
    {"path": STR},
    required=("path",),
)
def delete_file(path: Path, args: dict):
    # This tool exists because it did not, and its absence had a cost: asked to delete a
    # file from the Desktop, the only route available was `shell` with `rm`, which is both
    # the least supervised path in the system and the one that destroys rather than
    # recovers. A first-class action means the permission check applies and the Trash does
    # the rest.
    return {"trashed": args["path"], "where": sandbox.remove(args["path"])}


def check_code(path: Path, args: dict):
    """Per-file and whole-project are the same question over two scopes.

    They were `diagnostics` and `check_code`, and the split cost more than a schema. It cost
    the fast one its availability: `diagnostics` was hidden entirely when no language server
    could serve the folder, so on those projects the only way to ask "did I just break this"
    was the full build. And it left the choice of scope to be made *before* the answer, when
    the thing that decides it is simply whether you are mid-edit or finishing.

    Whether `path` is a file decides which, and a file with no server behind it falls through
    to the project checker rather than reporting nothing — the point is that the question is
    always answerable, not that it is always answered the same way.
    """
    from kith.tools import semantics

    wanted = args.get("path") or "."
    target = Path(sandbox.resolve(wanted))
    if target.is_file() and semantics.available(target.parent):
        from kith.infra import permissions

        permissions.require_path("read", target, sandbox.root())
        found = semantics.diagnostics(target)
        if isinstance(found, dict) and not found.get("unavailable"):
            return {"path": str(wanted), "engine": "language server", **found}
    return sandbox.check_code(str(wanted))


def glob(path: Path, args: dict):
    """Listing a directory is a glob with no pattern, so it is not a second tool.

    `list_files` was that second tool, and the pair cost a schema and a decision to answer one
    question — "what is in here" — in two ways that differ only in whether you already know
    what you are looking for. A model that wants the listing now omits the pattern; one that
    still sends `*` or `.` gets the listing too, because those are the same request typed by
    someone expecting the old tool.
    """
    pattern = str(args.get("pattern") or "").strip()
    where = args.get("path") or "."
    # `**` and `**/*` are deliberately NOT here. They ask for everything underneath, and
    # answering them with a one-level listing would drop the recursion silently — the failure
    # this whole merge is meant not to introduce.
    if pattern in ("", "*", ".", "./"):
        return sandbox.list_files(where)
    return sandbox.glob(pattern, where)


def grep(path: Path, args: dict):
    wanted = many(args, "patterns", "pattern")
    if not wanted:
        return {"error": "Nothing to search for — `patterns` is a list of things to look for."}
    where, only = args.get("path") or ".", args.get("glob")
    if len(wanted) == 1:
        return sandbox.grep(wanted[0], where, only)
    # Headed and joined, for the same reason `_read_several` joins: one shape out of one tool.
    return "\n\n".join(f"===== {one} =====\n{sandbox.grep(one, where, only)}" for one in wanted)


def _files(path: Path, args: dict):
    wanted = many(args, "patterns", "pattern")
    if len(wanted) <= 1:
        return glob(path, {"pattern": wanted[0] if wanted else "", "path": args.get("path")})
    return {one: glob(path, {"pattern": one, "path": args.get("path")}) for one in wanted}


def _definitions(path: Path, args: dict):
    from kith.tools import semantics

    return semantics._find(path, args)


_SEARCH_ACTIONS = {
    "files": (_files, ()),
    "text": (grep, ("patterns",)),
    "definitions": (_definitions, ("name",)),
}
actions.MERGED.add("search")


@tool(
    "search",
    (
        "Find things in code without reading it all. `files`: files by name, newest first — "
        "'where are the tests', 'which components exist'. Use `**/*.tsx` style patterns, or none "
        "to list a folder. `text`: search inside files (ripgrep) and get back matching lines with "
        "file:line numbers — your way to find the needle without loading whole haystacks into "
        "your head; then read_file just that slice. `definitions`: where a function, class or "
        "method is defined and used. If what you are looking for is the NAME of one, use this "
        "rather than `text`: text matching also returns the word in comments, in strings, inside "
        "longer names, and every unrelated variable that happens to share it — and you pay for "
        "reading all of that to find out which is which. To rename one, `edit_files` `rename`."
    ),
    {
        "action": actions.action(_SEARCH_ACTIONS, "What to look for."),
        "patterns": {
            **LIST_STR,
            "description": (
                "files: name globs like '**/*.py' (none lists the folder). text: regexes or "
                "literals — a LIST: when you have three things to look for, put all three here "
                "rather than searching three times."
            ),
        },
        "path": {
            **STR,
            "description": (
                "files / text: where to look (default: your whole folder). definitions: the file "
                "the name appears in (exact, via the language server) or a folder (parser, 19 "
                "languages)."
            ),
        },
        "glob": {**STR, "description": "text: only files whose name matches, e.g. '*.md'."},
        "name": {**STR, "description": "definitions: the exact function, class or method name."},
        "near_line": {
            **INT,
            "description": "definitions: a line, to pick the right one when the name repeats.",
        },
    },
    required=("action",),
)
def search(path: Path, args: dict):
    return actions.dispatch("search", path, args, _SEARCH_ACTIONS)
