"""Every act, with every argument it takes, inside a script as well as on its own.

Of the 102 scripts written in the first two days of testing two games (from 2026-12-21), 11 were
refused before they ran, and most asked for something the same act takes outside a script:
`click(x=, y=)`, `look(full=True)`, `console(all=True)`, a `drag` between two points. The rest were a
list of acts as JSON, command-style lines, and JavaScript.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kith.domain import browser_script as bs
from kith.tools import browser as tool


def recording(calls: list, answers: dict | None = None):
    def drive(act: str, args: dict) -> dict:
        if act != "tabs":
            calls.append((act, {key: value for key, value in args.items() if key != "quiet"}))
        return {"url": "http://localhost:5173/", "title": "Game", **(answers or {}).get(act, {})}

    return drive


def ran(script: str, answers: dict | None = None) -> tuple[bs.Outcome, list]:
    calls: list = []
    found = {"click": {"clicked": "it"}, "wait": {"found": True, "waited": "yes"}, **(answers or {})}
    return bs.run(script, recording(calls, found)), calls


# --------------------------------------------------------------------------- the two lists agree


def tool_arguments() -> dict:
    from kith.tools import registry

    return registry.require("browser").properties


#: Every argument the tool has, with a value an act would pass on.
FULL = {
    **{name: "a" for name, kind in tool_arguments().items() if kind.get("type") == "string"},
    **{name: True for name, kind in tool_arguments().items() if kind.get("type") == "boolean"},
    **{name: 200 for name, kind in tool_arguments().items() if kind.get("type") in ("number", "integer")},
    "to": {"text": "b"}, "input": {"a": 1}, "files": ["a"], "sizes": ["phone"], "button": "right", "login": "",
}  # fmt: skip
#: An act that branches on its `action` is asked once for each.
WAYS = {
    "mock": ("add", "clear"),
    "record": ("start", "stop"),
    "storage": ("set", "save"),
    "press": ("", "down"),
}


def test_every_act_is_a_function_that_takes_everything_the_act_does(monkeypatch):
    monkeypatch.setattr(tool, "_upload_files", lambda args, *_: {key: args[key] for key in ("files", "into")})
    missing = []
    for act in tool.ACTS:
        if act in ("script", "playwright"):
            assert act in bs.NOT_IN_A_SCRIPT, f"{act} says why it is not a function"
            continue
        if act not in bs.FUNCTIONS:
            missing.append(act)
            continue
        for action in WAYS.get(act, ("",)):
            # A look's `name` is another way of looking — see below — and so is its `count`.
            full = {key: value for key, value in FULL.items() if act != "look" or key != "name"}
            wanted = tool._arguments(act, {**full, "action": action})
            assert isinstance(wanted, dict), wanted
            if act == "look":
                for without in (("count", "hold"), ("count", "hold", "text", "selector", "ref")):
                    asked = {key: value for key, value in FULL.items() if key not in without}
                    more = tool._arguments(act, {**asked, "name": "" if "ref" in asked else "home"})
                    assert isinstance(more, dict), more
                    wanted = {**wanted, **more}
            # `phase` is what the shell calls press's action.
            names = {"action" if key == "phase" else key for key in wanted}
            missing += [f"{act}({key}=)" for key in sorted(names) if key not in bs.FUNCTIONS[act]]
    # `save_test` reads its own arguments; the schema's words for it are these two.
    assert {"path", "name"} <= set(bs.FUNCTIONS["save_test"])
    assert missing == []


# --------------------------------------------------------------------------- pointing


@pytest.mark.parametrize(
    ("script", "act", "sent"),
    [
        ("click(x=40, y=60)", "click", {"x": 40, "y": 60}),
        ("click(40, 60)", "click", {"x": 40, "y": 60}),
        ('click({"x": 40, "y": 60})', "click", {"x": 40, "y": 60}),
        ('click(text="Save")', "click", {"text": "Save"}),
        ('click(ref="e4", count=2)', "click", {"ref": "e4", "count": 2}),
        ('click("#btn-play")', "click", {"text": "#btn-play"}),
        ('hover({"selector": "#game"})', "hover", {"selector": "#game"}),
        ("hover(x=1, y=2)", "hover", {"x": 1, "y": 2}),
        ("drag(x=500, y=400, by_x=300)", "drag", {"x": 500, "y": 400, "to": {"by_x": 300, "by_y": 0}}),
        (
            'drag({"x": 500, "y": 400}, {"x": 800, "y": 400})',
            "drag",
            {"x": 500, "y": 400, "to": {"x": 800, "y": 400}},
        ),
        ('drag("Card", to={"text": "Done"})', "drag", {"text": "Card", "to": {"text": "Done"}}),
        ('drag("e4", "e9")', "drag", {"ref": "e4", "to": {"ref": "e9"}}),
        ("look(full=True)", "look", {"whole": False, "labels": False, "full": True}),
        ('look(text="Total")', "look", {"whole": False, "labels": False, "text": "Total"}),
        ('console("error", all=True)', "console", {"all": True, "level": "error"}),
        ('resize(preset="phone")', "resize", {"preset": "phone"}),
        ('resize(ratio="9:16")', "resize", {"ratio": "9:16"}),
        ('type("hi", ref="e3")', "type", {"text": "hi", "slowly": False, "ref": "e3"}),
        ('js("el => el.id", ref="e3")', "js", {"code": "el => el.id", "ref": "e3"}),
        ('press("w+Space", hold=400)', "press", {"key": "w+Space", "hold": 400}),
        ('press(" ")', "press", {"key": "Space"}),
        ('network(ref="n3")', "network", {"all": False, "ref": "n3"}),
        ('switch("t2")', "switch", {"tab": "t2"}),
        ('mock(action="clear", id="m1")', "mock", {"action": "clear", "id": "m1"}),
        ('mock("/api", status=500, hold=200)', "mock", {"action": "add", "url": "/api", "status": 500, "text": "", "hold": 200}),
    ],
)  # fmt: skip
def test_what_works_outside_a_script_works_in_one(script: str, act: str, sent: dict):
    out, calls = ran(script)

    assert out.failure == ""
    assert calls == [(act, sent)]


def test_half_a_point_is_a_mistake_and_says_what_is_missing():
    out, calls = ran("click(x=40)")

    assert "y" in out.failure
    assert calls == []


def test_a_key_held_down_is_let_go_when_the_script_ends_however_it_ends():
    out, calls = ran('hold("w")\npress("Space")\nfail("enough")')

    assert out.failure == "line 3: enough"
    assert calls == [
        ("press", {"key": "w", "phase": "down"}),
        ("press", {"key": "Space"}),
        ("press", {"key": "", "phase": "up"}),
    ]


def test_a_key_let_go_by_the_script_is_not_let_go_again():
    _, calls = ran('hold("w")\nrelease("w")')

    assert calls == [("press", {"key": "w", "phase": "down"}), ("press", {"key": "w", "phase": "up"})]


# --------------------------------------------------------------------------- values


def test_an_object_from_the_page_is_a_dictionary():
    out, _ = ran(
        'state = js("GAME")\n'
        'assert state["player"]["hp"] == 100\n'
        "assert state.player.x < 50\n"
        'if "boss" in state:\n'
        '    fail("too soon")\n'
        "for key in state:\n"
        "    note(key, len(state))\n"
        'note(f"player: {state.player}")',
        {"js": {"value": json.dumps({"wave": 1, "player": {"hp": 100, "x": 40}})}},
    )

    assert out.failure == ""
    assert out.notes == ["wave 2", "player 2", 'player: {"hp": 100, "x": 40}']


@pytest.mark.parametrize("read", ['state["hp"]', "state.hp"])
def test_a_key_that_is_not_there_says_which_are(read: str):
    out, _ = ran(f"state = js('GAME')\nnote({read})", {"js": {"value": '{"health": 3, "wave": 1}'}})

    assert out.failure == 'line 2: there is no "hp" in it — it has: health, wave'


def test_a_dictionary_is_a_value_like_any_other():
    out, _ = ran('at = {"x": 1, "ok": true, "none": null}\nnote(at, at["ok"], at["none"])')

    assert out.failure == ""
    assert out.notes == ['{"x": 1, "ok": true, "none": null} True None']


# --------------------------------------------------------------------------- other shapes


def test_a_list_of_acts_as_json_is_run_as_the_script_it_means():
    out, calls = ran(
        json.dumps(
            [
                {"act": "resize", "width": 1280, "height": 800},
                {"act": "open", "url": "http://127.0.0.1:8742/", "new_tab": False},
                {"act": "wait", "selector": "#btn-play"},
                {"act": "click", "x": 3, "y": 4},
            ],
            indent=2,
        )
    )

    assert out.failure == ""
    assert [act for act, _ in calls] == ["resize", "open", "wait", "click"]
    assert calls[3] == ("click", {"x": 3, "y": 4})


def test_a_wait_that_misses_stops_a_list_of_acts():
    """A list has no `if` to look at the answer with, so what it waits for is what it needs."""
    out, calls = ran(
        '[{"act": "wait", "text": "Paid"}, {"act": "click", "text": "Next"}]', {"wait": {"found": False}}
    )

    assert out.failure.startswith('line 1: expected "Paid"')
    assert [act for act, _ in calls] == ["wait"]


def test_lines_written_like_commands_are_run_as_the_calls_they_mean():
    out, calls = ran('wait text="Route 53"\n\nlook full=true\nclick "Save"\npress Enter\nreload')

    assert out.failure == ""
    assert [act for act, _ in calls] == ["wait", "look", "click", "press", "reload"]
    assert calls[0][1]["text"] == "Route 53"
    assert calls[1][1]["full"] is True


@pytest.mark.parametrize("script", ["open the page and click save", "click Save the changes now"])
def test_a_sentence_is_not_taken_for_a_command(script: str):
    with pytest.raises(bs.ScriptError):
        bs.check(script)


@pytest.mark.parametrize(
    "code",
    [
        "const t = document.title; t",
        "document.querySelector('#hud').innerText",
        "(() => { return 1 })()",
        "return window.GAME.wave;",
    ],
)
def test_javascript_is_answered_with_the_call_that_runs_it(code: str):
    with pytest.raises(bs.ScriptError) as refused:
        bs.check(code)

    assert f'browser(act: "js", code: {json.dumps(code)})' in str(refused.value)


def test_long_javascript_is_answered_with_the_call_and_not_the_code_again():
    code = "const rows = [...document.querySelectorAll('tr')];\n" * 20
    with pytest.raises(bs.ScriptError) as refused:
        bs.check(code)

    assert 'browser(act: "js", code: …)' in str(refused.value)
    assert len(str(refused.value)) < 400


@pytest.mark.parametrize("act", ["playwright", "script"])
def test_what_cannot_be_in_a_script_says_where_it_goes(act: str):
    with pytest.raises(bs.ScriptError) as refused:
        bs.check(f'{act}("x")')

    assert f'act: "{act}"' in str(refused.value) or "one script" in str(refused.value)


def test_an_act_named_without_brackets_says_to_call_it():
    out, _ = ran("n = 1\nreload")

    assert "reload()" in out.failure


# --------------------------------------------------------------------------- acts the server finishes


def test_an_act_that_keeps_a_file_goes_through_the_same_door_as_outside(monkeypatch, db):
    """`pdf`, `downloads`, `storage`, `upload` check paths on this side; a script gets no way round."""
    from kith.infra import permissions, renderer

    asked = []

    def refuse(kind, path, root):
        asked.append(kind)
        raise RuntimeError("not yours to read")

    monkeypatch.setattr(permissions, "require_path", refuse)
    sent = []
    monkeypatch.setattr(
        renderer, "browse", lambda act, owner, args=None: sent.append(act) or {"url": "http://localhost/"}
    )

    out = tool.browser(Path(), {"act": "script", "script": 'upload("#file", ["notes.txt"])'})

    assert "not yours to read" in out["failure"]
    assert asked == ["read"]
    assert "upload" not in sent


def test_a_pdf_from_a_script_is_saved_like_any_other(monkeypatch, db):
    import base64

    from kith.infra import renderer
    from kith.infra import workspace as sandbox

    kept = {}
    monkeypatch.setattr(sandbox, "write_bytes", lambda path, data: kept.update({path: data}) or path)
    monkeypatch.setattr(
        renderer,
        "browse",
        lambda act, owner, args=None: {"url": "http://localhost/", "pdf": base64.b64encode(b"%PDF").decode()},
    )

    out = tool.browser(Path(), {"act": "script", "script": 'note(pdf("out/page"))'})

    assert "failure" not in out
    assert kept == {"out/page.pdf": b"%PDF"}
    assert out["notes"] == "out/page.pdf"


def test_a_space_is_a_key_outside_a_script_too():
    assert tool._arguments("press", {"key": " "}) == {"key": "Space"}


def test_a_key_is_held_and_let_go_outside_a_script_by_the_action():
    assert tool._arguments("press", {"key": "w", "action": "down"}) == {"key": "w", "phase": "down"}
    assert tool._arguments("press", {"action": "up"}) == {"key": "", "phase": "up"}
    assert "down or up" in str(tool._arguments("press", {"key": "w", "action": "sideways"}))
