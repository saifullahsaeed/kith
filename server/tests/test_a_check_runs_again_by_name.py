"""A script that passed, kept in the project and run again by its name; and a picture of a page kept
to hold the next one to.

In the first two days (from 2026-12-21) the same flows were typed out again after nearly every edit:
102 scripts, most of them a variation of one before. A check costs a name to run again.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from kith.infra import browser_kept as kept
from kith.infra import permissions
from kith.kernel import session_context, stopping
from kith.tools import browser as tool

PNG = base64.b64encode(b"\x89PNG a picture").decode()
APP = "http://localhost:5173/orders"


class Shell:
    """The desktop app: a browser for each owner, and an `expect` that finds only what is there."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.there = {"Orders", "Saved"}
        self.url = APP
        self.steps: list[dict] = []
        self.looks: list[dict] = [{"png": PNG, "width": 1280, "height": 800}]

    def __call__(self, act: str, owner: str = "", args: dict | None = None) -> dict:
        args = args or {}
        self.calls.append((act, owner, args))
        out: dict = {"url": self.url, "title": "Orders"}
        if act == "wait":
            found = args.get("text") in self.there
            return {**out, "found": found, "waited": "it is there" if found else "not in 10s"}
        if act == "click":
            return {**out, "clicked": args["text"]}
        if act == "elements":
            return {**out, "elements": 'e1 button "Add"\ne12 link "Home"'}
        if act == "steps":
            return {**out, "steps": self.steps}
        if act == "look":
            return {**out, "pictures": [dict(one) for one in self.looks]}
        return out

    def did(self, owner: str = "") -> list[str]:
        return [act for act, who, _ in self.calls if who == owner]


@pytest.fixture
def shell(monkeypatch, db: Path) -> Shell:
    from kith.infra import renderer

    made = Shell()
    monkeypatch.setattr(renderer, "browse", made)
    tool._last_passed.clear()
    return made


@pytest.fixture
def folder(never_the_real_workspace: Path) -> Path:
    return never_the_real_workspace / ".kith" / "checks"


def ask(**args) -> dict:
    return tool.browser(Path(), {"act": "script", **args})


PASSES = 'click("Add")\nexpect("Saved")'

# --------------------------------------------------------------------------- keeping one


def test_a_script_with_a_name_is_kept_once_it_has_passed(shell, folder: Path):
    out = ask(name="Add an order", script=PASSES)

    assert "error" not in out and "failure" not in out
    assert out["saved"].startswith(".kith/checks/add-an-order.check")
    text = (folder / "add-an-order.check").read_text()
    assert text.splitlines()[0] == "# Add an order"
    assert f"# starts at {APP}" in text
    assert text.rstrip().endswith(PASSES)


def test_it_passes_the_way_it_will_be_run_out_of_sight_from_its_own_start(shell):
    """In a browser of its own, so the page in front of the person is where they left it — and so
    what is saved is known to pass from a cold start, not only after the clicks before it."""
    ask(name="Add an order", script=PASSES)

    assert set(shell.did()) <= {"tabs"}  # the person's: asked where it is, and nothing else
    own = shell.did("#check")
    assert own[0] == "forget" and own[-1] == "forget"
    opened = next(args for act, who, args in shell.calls if act == "open")
    assert opened["url"] == APP
    assert own.index("open") < own.index("click")


def test_a_script_that_opens_its_own_page_starts_there(shell, folder: Path):
    ask(name="home", script=f'open("http://localhost:5173/")\n{PASSES}')

    assert [args["url"] for act, _, args in shell.calls if act == "open"] == ["http://localhost:5173/"]
    assert "# starts at" not in (folder / "home.check").read_text()


def test_one_that_fails_is_not_kept_and_shows_where_it_stopped(shell, folder: Path):
    out = ask(name="gone", script='click("Add")\nexpect("Deleted")')

    assert out["failure"].startswith("line 2: expected")
    assert "saved" not in out and not (folder / "gone.check").exists()
    # The page as it was when it stopped: his own tab never saw it.
    assert out["shots"].startswith("as it stopped: ")
    assert "button" in out["elements"] and "e1 " not in out["elements"]  # refs of a page that is gone


def test_the_last_script_that_passed_is_kept_without_sending_it_again(shell, folder: Path):
    assert "nothing to keep" in ask(name="orders", action="save")["error"]
    ask(script=PASSES)

    out = ask(name="orders", action="save")

    assert out["saved"].startswith(".kith/checks/orders.check")
    assert PASSES in (folder / "orders.check").read_text()


def test_acts_sent_as_a_list_are_kept_as_the_script_they_are(shell, folder: Path):
    ask(name="listed", script='[{"act": "click", "text": "Add"}, {"act": "wait", "text": "Saved"}]')

    assert "click(" in (folder / "listed.check").read_text()
    assert "failure" not in ask(name="listed")


def test_one_that_checks_nothing_says_so(shell):
    assert "checks nothing" in ask(name="clicks", script='click("Add")')["notes"]
    assert "checks nothing" not in str(ask(name="orders", script=PASSES).get("notes"))
    assert "checks nothing" not in str(ask(name="seen", script='assert visible("Orders")').get("notes"))


@pytest.mark.parametrize("url", ["https://example.com/login", "http://localhost:5173/login"])
def test_a_password_is_never_written_down(shell, folder: Path, url: str):
    """An app of his own as well: the file goes into git with the code, and people reuse passwords."""
    shell.steps = [{"kind": "open"}, {"kind": "fill", "secret": True}]
    shell.url = url
    out = ask(name="sign in", script=f'fill("Password", "made-up")\n{PASSES}')
    assert out["ran"].startswith("passed")
    assert out["saved"].startswith("not saved") and "login" in out["saved"]
    assert not folder.exists()


def test_a_name_in_any_language_is_a_file_of_its_own(shell, folder: Path):
    ask(name="إضافة طلب", script=PASSES)
    assert [one.name for one in folder.iterdir()] == ["إضافة-طلب.check"]
    assert "error" in ask(name="../../!!", script=PASSES) or list(folder.parent.parent.glob("*.check")) == []
    assert "name" in ask(name="…", script=PASSES)["error"]


def test_an_agent_that_only_reads_runs_a_check_and_keeps_none(shell, folder: Path):
    ask(name="orders", script=PASSES)
    with session_context.reading_only():
        assert ask(name="orders")["ran"].startswith("passed")
        out = ask(name="another", script=PASSES)
    assert out["ran"].startswith("passed") and out["saved"].startswith("not saved")
    assert not (folder / "another.check").exists()


# --------------------------------------------------------------------------- running them


def test_a_check_that_passes_is_one_short_line(shell):
    ask(name="Add an order", script=PASSES)
    shell.calls.clear()

    out = ask(name="add an order")

    assert out["ran"].startswith("passed: Add an order — 3 acts in ")
    assert set(out) == {"ran"}
    assert set(shell.did()) <= {"tabs"}


def test_the_pictures_a_check_takes_are_not_sent_each_time_it_passes(shell):
    assert "shots" in ask(name="pictured", script=f"look()\n{PASSES}")
    assert "shots" not in ask(name="pictured")
    looks(shell, "kept")
    ask(name="held", script='look(baseline="home")')
    assert "shots" in ask(name="held")  # still "kept": the shell says it had none, and this one is new


def test_a_check_that_fails_says_the_line_in_its_file(shell, folder: Path):
    ask(name="orders", script=PASSES)
    shell.there = {"Orders"}

    out = ask(name="orders")

    assert out["ran"].startswith("FAILED: orders")
    line = (folder / "orders.check").read_text().splitlines().index('expect("Saved")') + 1
    assert out["failure"].startswith(f"line {line}: expected")
    assert out["file"] == ".kith/checks/orders.check"


def test_all_of_them_is_a_line_each_with_a_picture_of_what_failed(shell):
    for name in ("one", "two"):
        ask(name=name, script=PASSES)
    ask(name="three", script='expect("Orders")')
    shell.there = {"Orders"}

    out = ask(all=True)

    assert out["ran"].startswith("1 of 3 checks passed in ")
    lines = out["checks"].splitlines()
    assert [line.split()[:2] for line in lines] == [["FAILED", "one"], ["passed", "three"], ["FAILED", "two"]]
    assert "line " in lines[0] and "expected" in lines[0]
    assert out["failure"] == "one, two"
    assert "one" in out["shots"] and "two" in out["shots"]
    # Each in a browser that has seen nothing: the last one's page is closed first.
    own = shell.did("#check")
    assert own.count("forget") >= 6


def test_a_run_of_all_stops_when_he_is_told_to_or_it_has_been_long_enough(shell, monkeypatch):
    for name in ("a", "b", "c"):
        ask(name=name, script=PASSES)
    monkeypatch.setattr(tool, "ALL_CHECKS_SECONDS", -1)
    assert "not run: a, b, c" in ask(all=True)["checks"]
    monkeypatch.setattr(tool, "ALL_CHECKS_SECONDS", 300)
    monkeypatch.setattr(stopping, "asked", lambda conversation: True)
    shell.calls.clear()
    out = ask(all=True)
    assert "stopped" in out["checks"] and shell.calls == []


def test_a_name_there_is_no_check_by_says_which_there_are(shell):
    assert "no checks" in ask(name="orders")["error"]
    ask(name="Orders", script=PASSES)
    out = ask(name="order")["error"]
    assert "Orders" in out
    assert "no checks" not in out


def test_the_list_says_each_and_where_it_starts(shell):
    assert "no checks" in ask(action="list")["checks"]
    ask(name="Orders", script=PASSES)
    assert ask(action="list")["checks"] == f"Orders — starts at {APP} (.kith/checks/orders.check)"


def test_what_a_check_may_do_on_a_website_is_asked_as_it_always_is(shell, monkeypatch):
    asked = []
    shell.url = "https://example.com/"
    monkeypatch.setattr(permissions, "require_site", lambda host, what: asked.append(host))
    ask(name="site", script='js("1")\nexpect("Saved")')
    assert "example.com" in asked


def test_a_check_leaves_the_window_alone(shell):
    assert "out of sight" in ask(name="shown", script='show()\nexpect("Saved")')["failure"]


def test_a_page_opened_from_its_file_starts_from_the_file(
    shell, never_the_real_workspace: Path, folder: Path
):
    from kith.infra import local_pages

    (never_the_real_workspace / "game").mkdir()
    (never_the_real_workspace / "game" / "index.html").write_text("<title>Game</title>")
    try:
        shell.url = local_pages.address("game/index.html")
        ask(name="game", script=PASSES)
    finally:
        local_pages._folders.clear()
    assert "# starts at game/index.html\n" in (folder / "game.check").read_text()


def test_a_script_that_checked_something_on_an_app_here_says_once_it_can_be_kept(shell):
    with session_context.working_in("chat"), session_context.a_turn():
        first, second = ask(script=PASSES), ask(script=PASSES)
        assert 'action: "save"' in first["notes"]
        assert "save" not in str(second.get("notes"))
        ask(name="orders", action="save")
    with session_context.working_in("other"), session_context.a_turn():
        shell.url = "https://example.com/"
        assert "save" not in str(ask(script=PASSES).get("notes"))


def test_a_key_held_when_he_is_told_to_stop_is_still_let_go(shell, monkeypatch):
    """The page is in front of the person: a key left down there types into their next minute."""

    def asked(conversation: str) -> bool:
        return any(args.get("phase") == "down" for _, _, args in shell.calls)

    monkeypatch.setattr(stopping, "asked", asked)
    out = ask(script='hold("w")\nclick("Add")')
    pressed = [args.get("phase") for act, _, args in shell.calls if act == "press"]
    assert "stopped" in out["failure"]
    assert pressed == ["down", "up"]
    assert "click" not in shell.did()


def test_a_script_stops_when_he_is_told_to(shell, monkeypatch):
    monkeypatch.setattr(stopping, "asked", lambda conversation: True)
    out = ask(script=PASSES)
    assert "stopped" in out["failure"]
    assert "click" not in shell.did()


# --------------------------------------------------------------------------- a picture kept


def looks(shell: Shell, baseline: str, **more) -> None:
    shell.looks = [
        {"png": PNG if baseline != "same" else "", "width": 1280, "height": 800, "baseline": baseline,
         "key": "1280x800@2x", **({"same": "the same as the picture kept of it"} if baseline == "same" else {}), **more}
    ]  # fmt: skip


@pytest.fixture
def pictures(never_the_real_workspace: Path) -> Path:
    return never_the_real_workspace / ".kith" / "scratch" / "baselines"


def test_a_look_with_a_name_keeps_the_picture_and_holds_the_next_to_it(shell, pictures: Path):
    looks(shell, "kept", note="nothing was kept at this size before")
    first = tool.browser(Path(), {"act": "look", "name": "Home page"})

    assert first["baseline"] == "kept" and first["shot"]
    assert (pictures / "home-page-1280x800@2x.png").read_bytes() == base64.b64decode(PNG)
    assert shell.calls[-1][2]["against"] == {}

    looks(shell, "same")
    second = tool.browser(Path(), {"act": "look", "name": "home page"})
    assert shell.calls[-1][2]["against"] == {"1280x800@2x": PNG}
    assert second["baseline"] == "same" and "image" not in second and "shot" not in second

    looks(shell, "different", note="0.4% of it differs, all of it in the 9×12 at 309,262")
    third = tool.browser(Path(), {"act": "look", "name": "home page"})
    assert third["baseline"] == "different" and "0.4%" in third["note"] and third["shot"]
    # What was kept is still what was kept: a difference never replaces it.
    assert (pictures / "home-page-1280x800@2x.png").read_bytes() == base64.b64decode(PNG)


def test_reset_replaces_it(shell, pictures: Path):
    looks(shell, "kept")
    tool.browser(Path(), {"act": "look", "name": "home", "reset": True, "sizes": ["phone"]})
    sent = shell.calls[-1][2]
    assert sent["update"] is True and sent["sizes"] == ["phone"]


def test_a_kept_picture_is_of_the_whole_window(shell):
    out = tool.browser(Path(), {"act": "look", "name": "home", "ref": "e4"})
    assert "whole" in out["error"] and not shell.calls


def test_in_a_script_a_picture_that_differs_stops_it_as_an_expect_does(shell, pictures: Path):
    looks(shell, "kept")
    out = ask(script='look(baseline="home", ignore=["#clock"])\nclick("Add")')
    assert "failure" not in out and "kept" in out["acts"]
    assert (pictures / "home-1280x800@2x.png").exists()
    assert next(args for act, _, args in shell.calls if act == "look")["ignore"] == ["#clock"]

    looks(shell, "same")
    out = ask(script='look(baseline="home")')
    assert "the same as the picture kept" in out["acts"] and "images" not in out

    looks(shell, "different", note="0.4% of it differs")
    out = ask(script='look(baseline="home")\nclick("Add")')
    assert out["failure"].startswith('line 1: the page is not as "home" was kept: 0.4% of it differs')
    assert out["shots"]
    assert out["acts"].count("click") == 0


def test_a_kept_picture_is_a_check(shell):
    looks(shell, "same")
    assert "checks nothing" not in str(ask(name="looks right", script='look(baseline="home")').get("notes"))


def test_an_agent_that_only_reads_compares_and_keeps_nothing(shell, pictures: Path):
    looks(shell, "kept")
    with session_context.reading_only():
        out = tool.browser(Path(), {"act": "look", "name": "home"})
        assert "not kept" in out["note"]
        assert "not kept" in ask(script='look(baseline="home")')["acts"]
    assert not pictures.exists()
    tool.browser(Path(), {"act": "look", "name": "home"})
    looks(shell, "same")
    with session_context.reading_only():
        assert tool.browser(Path(), {"act": "look", "name": "home"})["baseline"] == "same"


def test_the_folder_it_is_kept_in_is_not_committed(shell, never_the_real_workspace: Path):
    looks(shell, "kept")
    tool.browser(Path(), {"act": "look", "name": "home"})
    assert "scratch/" in (never_the_real_workspace / ".kith" / ".gitignore").read_text()


def test_names_become_plain_file_names():
    assert kept.slug("Add an order!") == "add-an-order"
    assert kept.slug("../../etc/passwd") == "etc-passwd"
    assert kept.slug("…") == ""
    assert len(kept.slug("x" * 300)) <= 60
