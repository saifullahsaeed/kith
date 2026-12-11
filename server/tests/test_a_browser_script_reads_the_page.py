"""What a `script` can say since 2026-12-07: `js()` for the page's own state, a pause, any key held,
and the text functions models reached for with a `.`.

Of the 39 scripts refused between Oct 28 and Dec 7, 20 were JavaScript — `document.querySelector`,
`window.innerHeight`, a game's `DS.sim.frames` — written where a script goes, because there was no
other way to read the page's state. The rest were `x.split()`, `round(...)`, `click "x"`.
"""

from __future__ import annotations

import pytest

from kith.domain import browser_script as bs


def drive_recording(calls: list, answers: dict | None = None):
    def drive(act: str, args: dict) -> dict:
        # The runner asks where the tab is before it starts; that is not one of the script's acts.
        if act != "tabs":
            calls.append((act, {key: value for key, value in args.items() if key != "quiet"}))
        return {"url": "http://localhost:5173/", **(answers or {}).get(act, {})}

    return drive


def test_js_hands_the_value_back_to_the_script():
    calls: list = []
    out = bs.run(
        'frames = js("DS.sim.frames")\nnote("next: " + str(frames + 1))',
        drive_recording(calls, {"js": {"value": "41"}}),
    )

    assert out.failure == ""
    assert out.notes == ["next: 42"]
    assert calls == [("js", {"code": "DS.sim.frames"})]


def test_js_with_a_ref_names_the_element():
    calls: list = []
    bs.run('js("(el) => el.value", "e4")', drive_recording(calls, {"js": {"value": '"x"'}}))

    assert calls == [("js", {"code": "(el) => el.value", "ref": "e4"})]


def test_a_pause_waits_for_time_itself(monkeypatch):
    slept: list = []
    monkeypatch.setattr(bs.time, "sleep", slept.append)
    calls: list = []

    out = bs.run("wait(seconds=0.5)\nwait(seconds=99)", drive_recording(calls))

    assert out.failure == ""
    assert slept == [0.5, 10.0]
    assert calls == []


def test_a_key_held_and_a_double_click_and_a_reset_reach_the_browser():
    calls: list = []
    out = bs.run(
        'press("ArrowUp", hold=1500)\nclick("Row", count=2)\nemulate(reset=True)',
        drive_recording(calls, {"click": {"clicked": "Row"}}),
    )

    assert out.failure == ""
    assert calls == [
        ("press", {"key": "ArrowUp", "hold": 1500}),
        ("click", {"text": "Row", "count": 2}),
        ("emulate", {"reset": True}),
    ]


@pytest.mark.parametrize(
    ("script", "said"),
    [
        ("t = document.title", 'js("DS.sim.frames")'),
        ("const t = document.body.innerText;", "use js("),
        ('return "ok";', "use js("),
    ],
)
def test_javascript_written_as_a_script_is_pointed_at_js(script: str, said: str):
    with pytest.raises(bs.ScriptError) as refused:
        bs.check(script)

    assert said in str(refused.value)


def test_the_text_functions_models_reached_for():
    out = bs.run(
        'note(join(", ", split("a b c")), upper("x"), strip("  y "), replace("a-b", "-", "+"), '
        'round(3.14159, 2), abs(-2), min(3, 9), max([1, 7]), float("2.5"))',
        drive_recording([]),
    )

    assert out.failure == ""
    assert out.notes == ["a, b, c X y a+b 3.14 2 3 7 2.5"]


def test_a_report_called_on_its_own_line_is_kept():
    """`audit()` on a line of its own was an audit nobody saw — found in the first real review."""
    out = bs.run(
        "audit()\nperf()",
        drive_recording([], {"audit": {"audit": "2 problems"}, "perf": {"perf": "LCP 900ms good"}}),
    )

    assert out.failure == ""
    assert out.notes == ["audit: 2 problems", "perf: LCP 900ms good"]


def test_type_into_a_field_is_a_fill():
    calls: list = []
    bs.run('type("tea", into="Search")', drive_recording(calls))

    assert calls == [("type", {"text": "tea", "slowly": False, "into": "Search"})]
