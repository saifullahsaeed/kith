"""The tool registry: every tool complete, callable, and reachable.

Tools used to be two parallel lists — 51 schema declarations in one place, 51
handlers in another — with nothing checking they matched. A schema with no handler
was an error only the model discovered; a handler with no schema was dead code.
Co-locating them makes that impossible by construction, and these tests hold the
line on the parts construction cannot enforce: that the schemas are well formed,
that every declared argument is real, and that dispatch behaves when it is asked
for something that does not exist.

Deliberately no test asserting a specific tool count. That would fail every time
someone adds a tool, which trains people to update the number without reading why.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kith import tools
from kith.tools import registry
from kith.tools.aliases import ALIASES

ALL = registry.all_tools()


def test_there_are_tools() -> None:
    assert ALL, "no tools registered — the package imports are the registration"


@pytest.mark.parametrize("name", sorted(ALL))
def test_schema_is_well_formed(name: str) -> None:
    schema = ALL[name].schema()
    assert schema["type"] == "function"
    function = schema["function"]
    assert function["name"] == name
    assert function["description"].strip(), f"{name} has no description"
    parameters = function["parameters"]
    assert parameters["type"] == "object"
    assert isinstance(parameters["properties"], dict)
    assert isinstance(parameters["required"], list)


@pytest.mark.parametrize("name", sorted(ALL))
def test_required_arguments_are_declared(name: str) -> None:
    """A required argument missing from properties is invisible to the model — it
    would be told the call is invalid without being told what to send."""
    entry = ALL[name]
    undeclared = set(entry.required) - set(entry.properties)
    assert not undeclared, f"{name} requires {sorted(undeclared)} but does not declare them"


@pytest.mark.parametrize("name", sorted(ALL))
def test_every_property_has_a_type(name: str) -> None:
    for argument, shape in ALL[name].properties.items():
        assert isinstance(shape, dict), f"{name}.{argument} is not a schema object"
        assert "type" in shape or "enum" in shape, f"{name}.{argument} has neither type nor enum"


@pytest.mark.parametrize("name", sorted(ALL))
def test_handler_takes_path_and_args(name: str) -> None:
    """Uniform signature — dispatch passes positionally, so it is not optional."""
    import inspect

    parameters = list(inspect.signature(ALL[name].run).parameters)
    assert parameters[:2] == ["path", "args"], f"{name} handler takes {parameters}"


def test_registering_a_duplicate_is_refused() -> None:
    """Last-wins would silently change what Kith can do, with nothing to show it."""
    existing = next(iter(ALL))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(ALL[existing])


def test_scoping_returns_only_what_was_asked_for() -> None:
    """Mode scoping is a token saving on every round, so it has to actually scope."""
    wanted = {"memory", "tasks"}
    scoped = tools.tool_schemas(only=wanted)
    assert {s["function"]["name"] for s in scoped} == wanted


def test_scoping_ignores_names_that_do_not_exist() -> None:
    scoped = tools.tool_schemas(only={"memory", "nonexistent_tool"})
    assert {s["function"]["name"] for s in scoped} == {"memory"}


def test_unknown_tool_reports_rather_than_raises(db: Path) -> None:
    """A bad tool name must reach the model as a result it can act on."""
    result = tools.run_tool("definitely_not_a_tool", {}, db)
    assert result["ok"] is False
    assert "unknown tool" in result["error"]


def test_unknown_tool_suggests_the_real_one(db: Path) -> None:
    """He invents names; a bare refusal teaches him nothing and he guesses again."""
    assert "shell" in tools.run_tool("run_command", {}, db)["error"]
    assert "tasks" in tools.run_tool("mark_task_as_doing", {}, db)["error"]


@pytest.mark.parametrize(
    "gone,now",
    [
        ("add_task", "tasks"),
        ("update_task", "tasks"),
        ("list_tasks", "tasks"),
        ("plan_work", "tasks"),
        ("checklist", "tasks"),
        ("take_in_shared_tasks", "tasks"),
        ("add_deliverable", "design"),
    ],
)
def test_a_board_tool_is_pointed_at_what_replaced_it(db: Path, gone: str, now: str) -> None:
    """The board went on 2026-12-06 and old transcripts still hold its tools. A suggestion rather
    than a translation: a board task's id means nothing to a list numbered by position."""
    assert gone not in ALL
    assert ALIASES.get(gone) == now
    out = tools.run_tool(gone, {"id": 1}, db)
    assert out["ok"] is False
    # The name it suggests, not the name it was called by: "list_tasks" already contains "tasks".
    assert out["error"].replace(gone, "").count(now) >= 1, out["error"]


def test_a_typo_is_matched_by_spelling(db: Path) -> None:
    assert "memory" in tools.run_tool("memroy", {}, db)["error"]


def test_an_unguessable_name_still_gets_direction(db: Path) -> None:
    error = tools.run_tool("zzzz_qqqq_xxxx", {}, db)["error"]
    assert "tools you were given" in error


@pytest.mark.parametrize("alias,real", sorted(ALIASES.items()))
def test_every_alias_points_at_a_real_tool(alias: str, real: str) -> None:
    """An alias to a renamed or deleted tool would send him somewhere that isn't there."""
    assert real in ALL, f"alias {alias!r} points at {real!r}, which is not registered"
    assert alias not in ALL, f"alias {alias!r} is also a real tool name"


def test_a_failing_tool_is_reported_not_raised(db: Path) -> None:
    """The stream must survive a tool blowing up — the model gets told instead."""
    result = tools.run_tool("show_canvas", {"files": ["no/such/design.html"]}, db)
    assert isinstance(result, dict)
    assert result["ok"] is False
    assert "no/such/design.html" in result["error"]


class TestADescriptionMatchesTheCode:
    """Every one of these was a real contradiction between what a tool said and what it did.

    A tool description is not documentation — it is the only thing the model reads before
    choosing, and it is re-sent on every round. A wrong one produces a wrong call that looks
    like a right one.
    """

    def test_no_tool_claims_to_default_to_the_home_directory(self):
        """`list_files` and `grep` said "your home"; every handler is `args.get("path") or "."`,
        which resolves against the workspace. The model could omit `path` expecting a machine-wide
        search and silently get workspace-scoped results."""
        import kith.tools  # noqa: F401 - registers every tool
        from kith.tools import registry

        claiming = [
            name
            for name in registry.names()
            if "home" in (registry.require(name).description or "").lower()
            or any(
                "home" in str(p.get("description", "")).lower()
                for p in registry.require(name).properties.values()
            )
        ]
        assert not claiming, f"these describe a home-directory default the handlers do not have: {claiming}"

    def test_the_paging_schema_does_not_state_a_default_it_cannot_keep(self):
        """`page` takes a per-tool default — `list_projects` uses 5, others 10 —
        while `LIMIT` rides on ten tools. A number in that shared text is wrong for whichever
        tool does not use it."""
        from kith.tools import paging

        assert str(paging.DEFAULT_LIMIT) not in paging.LIMIT["description"]
        assert str(paging.MAX_LIMIT) in paging.LIMIT["description"]

    def test_finding_a_name_says_both_engines_exist(self):
        """There used to be two tools for this — `definition`/`references` from a language
        server, `find_symbol` from a parser — and each had to name the other, because a model
        reaching for the wrong one first ate an error. There is one now (`search`, action
        `definitions`), so what it owes the caller instead is that two engines can answer: the
        parser's answer is honest but weaker, and a caller told nothing cannot know which it
        got. The result names the one that did, under `engine`.

        Read from the whole schema rather than the top-level text: since the merge into `search`
        the two engines are named where the choice is made, on `path`, and the model reads that
        description as surely as the tool's own."""
        import json

        import kith.tools  # noqa: F401
        from kith.tools import registry

        described = json.dumps(registry.require("search").schema())
        assert "language server" in described
        assert "parser" in described
