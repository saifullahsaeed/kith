"""A tool's description may only point at tools that exist.

Descriptions steer each other — grep's says "use `symbols` for a name", shell's sends servers to
`process` — and a pointer to a tool that has since been merged or removed is an instruction the
model cannot follow: it calls the old name, or gives up on the advice. This happened repeatedly
before the 2026-12-06 merges (`wait_for_agents` in `start_agents`, `find_symbol` in `grep`), and
nothing caught it, because each description was right on the day it was written.

What counts as pointing at a tool: a backticked word in a description that is the name of a tool
we once had (`aliases.RETIRED` / `ALIASES`) or one that is registered. The first kind fails.
"""

from __future__ import annotations

import re

from kith import tools
from kith.tools import aliases


def _descriptions() -> dict[str, tuple[str, set[str]]]:
    """Each tool's text, with its own action names — `memory`'s `recall` is an action, not the
    retired tool of that name."""
    out = {}
    for schema in tools.tool_schemas():
        fn = schema.get("function", schema)
        properties = (fn.get("parameters") or {}).get("properties") or {}
        texts = [fn.get("description", "")]
        for prop in properties.values():
            if isinstance(prop, dict):
                texts.append(str(prop.get("description") or ""))
        own = set((properties.get("action") or {}).get("enum") or [])
        out[fn["name"]] = ("\n".join(texts), own)
    return out


def test_no_description_names_a_tool_that_is_gone():
    live = set(tools.names())
    gone = (set(aliases.RETIRED) | set(aliases.ALIASES) | set(aliases.REMOVED)) - live
    stale = {
        name: sorted((set(re.findall(r"`([a-z_]+)`", text)) & gone) - own)
        for name, (text, own) in _descriptions().items()
    }
    stale = {name: words for name, words in stale.items() if words}
    assert not stale, f"descriptions point at tools that no longer exist: {stale}"


def test_every_merged_tool_lists_its_actions_and_needs_one_or_has_a_default():
    from kith.tools import actions

    schemas = {s["function"]["name"]: s["function"] for s in tools.tool_schemas()}
    for name in actions.MERGED:
        params = schemas[name]["parameters"]
        assert params["properties"]["action"]["enum"], name
        assert "action" in params.get("required", []) or name in actions.DEFAULTS, name


def test_an_old_name_still_runs_as_its_merged_action(db):
    """`wait_for_agents` and friends live on in long conversations' own history."""
    assert tools.dispatched("check_process", {"name": "x"}) == "shell.follow"
    assert (
        tools.dispatched("process", {"action": "start", "command": "npm run dev", "name": "web"})
        == "shell.background"
    )
    assert tools.dispatched("stop_process", {"name": "web"}) == "shell.stop"
    assert tools.dispatched("remember", {"content": "x"}) == "memory.remember"
    # A rename is changing files, so it went to `edit_files` rather than to `search` with the
    # rest of its family — from either old spelling.
    assert tools.dispatched("rename_symbol", {"symbol": "f"}) == "edit_files"
    assert tools.dispatched("symbols", {"action": "rename", "name": "f"}) == "edit_files"
    # Two merges old: `find_symbol` went to `symbols`, which went to `search`.
    assert tools.dispatched("find_symbol", {"name": "f"}) == "search.definitions"
    assert tools.dispatched("symbols", {"name": "f"}) == "search.definitions"
    assert tools.dispatched("run_tests", {}) == "check.tests"
    assert tools.dispatched("show_canvas", {"files": ["a.html"]}) == "design.show"
    assert tools.dispatched("start_agents", {"agents": []}) == "agents.start"
    answer = tools.run_tool("list_schedules", {}, db)
    assert answer["ok"] is True, answer


def test_a_merged_tool_says_what_an_action_is_missing(db):
    answer = tools.run_tool("memory", {"action": "remember"}, db)
    assert answer["ok"] is False
    assert "content" in answer["error"]
    answer = tools.run_tool("search", {}, db)
    assert answer["ok"] is False
    assert "files" in answer["error"] and "definitions" in answer["error"]


def test_a_git_tool_runs_as_the_git_command_it_was():
    from kith.tools import aliases

    _, commit = aliases.resolve("commit", {"message": "fix the 'cart' total"}, lambda n: n == "shell")
    assert commit["command"].startswith(
        "git add -A && git -c user.name=Kith -c user.email=kith@localhost commit -q -m "
    )
    assert "'\"'\"'cart'\"'\"'" in commit["command"]  # quoted, not a second argument
    _, changes = aliases.resolve("changes", {"commits": 5}, lambda n: n == "shell")
    assert changes["command"] == "git log -n 5 --stat"
    _, publish = aliases.resolve("publish", {"direction": "check"}, lambda n: n == "shell")
    assert publish["command"] == "git fetch && git status -sb"
