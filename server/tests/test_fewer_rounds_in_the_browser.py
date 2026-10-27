"""Fewer rounds of the model around the browser: what the server side of each one owns.

Measured on 2,514 of his browser calls, the page's own work was half an hour and the model rounds
between calls over three hours. Each of these takes rounds away — a script of acts in one call,
several sizes in one look, a second look that is a sentence, a login that signs itself in, an edit
whose answer says what the page did, an element list that says where each thing is written. The
shell's half of each is held by `desktop/src/web/*.dom.test.ts` in real Chromium; this is the half
that decides what he is told.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from kith.domain import browser_script
from kith.infra import renderer
from kith.kernel import session_context
from kith.tools import browser as browser_tool
from kith.tools import run_tool
from kith.tools.registry import require

PNG = base64.b64encode(b"\x89PNG not really").decode()


@pytest.fixture
def pictures(monkeypatch, tmp_path: Path):
    import kith.config

    monkeypatch.setattr(browser_tool, "_shots", lambda: tmp_path / "shots")
    monkeypatch.setattr(kith.config, "model_capabilities", lambda: {"images": True})


# --------------------------------------------------------------------------- #
# The script: checked before anything runs
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("script", "said"),
    [
        ("while True:\n    click('x')", "`while` loops are not allowed"),
        ("import os", "cannot import"),
        ("x = read()\nx.lower()", "`.` is not allowed"),
        ("def f():\n    pass", "cannot define functions"),
        ("open('u')\nexec('print(1)')", "`exec` is not something a script can call"),
        ("click('a', force=True)", "`click` has no `force`"),
        ("try:\n    click('a')\nexcept:\n    pass", "`try` is not allowed"),
        ("[c for c in 'ab']", "comprehensions are not allowed"),
        ("open(", "not valid script"),
    ],
)
def test_a_script_that_asks_for_something_it_may_not_do_is_refused_with_its_line(script, said):
    """Checked whole before the first act, so a mistake on line 9 is said before line 1 has
    opened anything — and the only names that resolve are the acts and the script's own."""
    with pytest.raises(browser_script.ScriptError) as refused:
        browser_script.check(script)
    assert said in str(refused.value)


def test_nothing_runs_when_the_script_is_refused():
    asked: list[str] = []
    with pytest.raises(browser_script.ScriptError):
        browser_script.run(
            "click('Sign in')\nwhile True:\n    pass", lambda act, args: asked.append(act) or {}
        )
    assert asked == []


# --------------------------------------------------------------------------- #
# The script: running it
# --------------------------------------------------------------------------- #


class Page:
    """A shell for a script to drive: a sign-in form that leads to a dashboard."""

    def __init__(self) -> None:
        self.url = "http://localhost:5191/login"
        self.asked: list[tuple[str, dict]] = []
        self.texts = {
            "http://localhost:5191/login": "Sign in Work email Password",
            "http://localhost:5191/home": "Dashboard 3 orders",
        }

    def __call__(self, act: str, args: dict) -> dict:
        self.asked.append((act, args))
        page = {"url": self.url, "title": "App"}
        if act == "open":
            self.url = args["url"]
            return {**page, "url": self.url}
        if act == "click":
            if args.get("text") == "Sign in" or args.get("ref") == "e7":
                self.url = "http://localhost:5191/home"
                return {"url": self.url, "title": "Home", "clicked": "Sign in"}
            return {**page, "clicked": "", "options": ["Sign in", "Forgot password?"]}
        if act == "wait":
            found = args["text"].lower() in self.texts[self.url].lower()
            return {
                **page,
                "found": found,
                "waited": f'"{args["text"]}" {"appeared" if found else "did not appear"}',
            }
        if act == "read":
            return {**page, "text": self.texts[self.url]}
        if act == "type":
            return {**page, "into": args.get("into") or args.get("ref")}
        if act == "look":
            return {**page, "pictures": [{"png": PNG, "width": 390, "height": 844, "size": "phone 390×844"}]}
        return page


def test_a_sign_in_is_one_call_and_every_act_is_quiet():
    """The acts in between are `quiet`: their element lists would be lists he never sees, and
    "unchanged" must be counted against the one he is actually given at the end."""
    page = Page()
    outcome = browser_script.run(
        'fill("Work email", "a@b.com")\nfill("Password", "hunter2")\nclick("Sign in")\nexpect("Dashboard")',
        page,
    )

    assert outcome.failure == ""
    assert [act for act, _ in page.asked] == ["tabs", "type", "type", "click", "wait"]
    assert all(args.get("quiet") is True for act, args in page.asked if act != "tabs")
    assert outcome.log[2] == '3: click "Sign in" → now at /home'
    assert "hunter2" not in "\n".join(outcome.log)


def test_an_expect_that_misses_stops_the_script_on_its_line_with_what_it_did():
    page = Page()
    outcome = browser_script.run('click("Sign in")\nexpect("Invoices")\nclick("Pay")', page)

    assert outcome.failure.startswith('line 2: expected "Invoices"')
    assert [act for act, _ in page.asked] == ["tabs", "click", "wait"]
    assert outcome.log == ['1: click "Sign in" → now at /home']


def test_a_click_that_finds_nothing_says_what_is_there():
    outcome = browser_script.run('click("Log in")', Page())

    assert "Sign in, Forgot password?" in outcome.failure


def test_visible_asks_once_without_waiting_and_branches():
    page = Page()
    outcome = browser_script.run(
        'if visible("Accept cookies"):\n    click("Accept")\nelse:\n    note("no banner")', page
    )

    assert page.asked[1:] == [
        (
            "wait",
            {"text": "Accept cookies", "selector": "", "url": "", "gone": False, "within": 0, "quiet": True},
        )
    ]
    assert outcome.notes == ["no banner"]


def test_a_loop_reads_each_row_and_a_bare_read_is_kept():
    page = Page()
    outcome = browser_script.run(
        'for name in ["a", "b"]:\n    fill("Work email", name + "@x.com")\nread()\nn = len(read())\nnote(f"{n} chars")',
        page,
    )

    assert [args.get("text") for act, args in page.asked if act == "type"] == ["a@x.com", "b@x.com"]
    assert outcome.notes == ["Sign in Work email Password", "27 chars"]


def test_the_limits_stop_a_script_and_say_so():
    outcome = browser_script.run("for i in range(51):\n    pass", Page())
    assert "at most 50 times" in outcome.failure

    clock = iter([0.0, 0.0, 200.0, 200.0, 200.0])
    outcome = browser_script.run('open("http://x")\nopen("http://y")', Page(), clock=lambda: next(clock))
    assert "ran past 120s" in outcome.failure


def test_a_mistake_found_while_running_is_a_failure_with_its_line():
    outcome = browser_script.run('open("http://localhost:5191/login")\nclick(missing)', Page())
    assert outcome.failure.startswith("line 2: `missing` is not set")


def test_an_assert_is_a_check_that_stops_it():
    outcome = browser_script.run('t = read()\nassert "orders" in t, "no orders on the page"', Page())
    assert outcome.failure == "line 2: no orders on the page"


# --------------------------------------------------------------------------- #
# The script through the tool
# --------------------------------------------------------------------------- #


def test_a_script_answers_once_with_the_log_the_pictures_and_the_list_against_what_he_saw(
    monkeypatch, pictures, db: Path
):
    page = Page()
    calls: list[tuple[str, dict]] = []

    def browse(act: str, owner: str = "", args: dict | None = None) -> dict:
        calls.append((act, dict(args or {})))
        if act == "elements":
            return {
                "url": page.url,
                "title": "Home",
                "elements": 'e31 button "Log out"',
                "errors": ["GET /api/x → 500"],
            }
        return page(act, args or {})

    monkeypatch.setattr(renderer, "browse", browse)
    result = run_tool(
        "browser",
        {"act": "script", "script": 'click("Sign in")\nexpect("Dashboard")\nlook(sizes=["phone"])'},
        db,
    )
    answer = result["result"]

    assert answer["ran"].startswith("3 acts in ")
    assert answer["acts"].splitlines()[0] == '1: click "Sign in" → now at /home'
    assert answer["elements"] == 'e31 button "Log out"'
    assert answer["errors"] == ["GET /api/x → 500"]
    assert answer["images"][0]["image"] == f"data:image/png;base64,{PNG}"
    assert "phone 390×844: picture 1 below" in answer["shots"]
    # Only the last call is asked for its list, and every call names the same turn.
    assert [act for act, _ in calls][-1] == "elements"
    assert "quiet" not in calls[-1][1]
    assert len({args["turn"] for _, args in calls}) == 1


def test_a_script_that_cannot_run_says_nothing_was_done(shell_never_called, db: Path):
    answer = browser_tool.browser(db, {"act": "script", "script": "import os"})
    assert answer["error"].startswith("The script did not run — nothing was done. line 1:")


@pytest.fixture
def shell_never_called(monkeypatch):
    def browse(*args, **kwargs):
        raise AssertionError("the shell was asked")

    monkeypatch.setattr(renderer, "browse", browse)


# --------------------------------------------------------------------------- #
# Look: several sizes, and a look that is a sentence
# --------------------------------------------------------------------------- #


def test_several_sizes_come_back_as_several_pictures_said_in_order(monkeypatch, pictures, db: Path):
    monkeypatch.setattr(
        renderer,
        "browse",
        lambda *a, **k: {
            "url": "u",
            "pictures": [
                {"png": PNG, "width": 390, "height": 844, "size": "phone 390×844"},
                {
                    "png": "",
                    "width": 1920,
                    "height": 1080,
                    "size": "desktop 1920×1080",
                    "same": "nothing has changed",
                },
            ],
        },
    )

    answer = browser_tool.browser(db, {"act": "look", "sizes": ["phone", "desktop"]})

    assert len(answer["images"]) == 1
    assert answer["shots"].splitlines()[1] == "desktop 1920×1080: nothing has changed"


def test_a_look_at_a_page_that_has_not_changed_carries_no_picture(monkeypatch, pictures, db: Path):
    said = "nothing has changed since your last look at this page at 1280×800, so no picture was sent"
    monkeypatch.setattr(
        renderer,
        "browse",
        lambda *a, **k: {"url": "u", "pictures": [{"png": "", "width": 1280, "height": 800, "same": said}]},
    )

    answer = browser_tool.browser(db, {"act": "look"})

    assert answer["same"] == said
    assert "image" not in answer and "shot" not in answer


def test_a_look_at_part_of_a_change_says_where(monkeypatch, pictures, db: Path):
    monkeypatch.setattr(
        renderer,
        "browse",
        lambda *a, **k: {
            "url": "u",
            "pictures": [
                {"png": PNG, "width": 320, "height": 80, "changed": "only part of the page changed"}
            ],
        },
    )

    answer = browser_tool.browser(db, {"act": "look"})

    assert answer["changed"] == "only part of the page changed"
    assert answer["image"].endswith(PNG)


def test_the_same_turn_is_named_on_every_call_of_a_turn_and_a_new_one_after(monkeypatch, db: Path):
    turns: list[str] = []
    monkeypatch.setattr(
        renderer, "browse", lambda act, owner="", args=None: turns.append(args["turn"]) or {"url": "u"}
    )

    with session_context.a_turn():
        browser_tool.browser(db, {"act": "read"})
        browser_tool.browser(db, {"act": "read"})
    with session_context.a_turn():
        browser_tool.browser(db, {"act": "read"})

    assert turns[0] == turns[1] != turns[2]


# --------------------------------------------------------------------------- #
# Logins
# --------------------------------------------------------------------------- #


def test_a_login_is_asked_for_by_name_and_what_it_did_is_said(monkeypatch, db: Path):
    asked: list[dict] = []
    said = "as admin — signed in with the kept sign-in for localhost:5191 in 0.9s."

    def browse(act: str, owner: str = "", args: dict | None = None) -> dict:
        asked.append(args or {})
        return {
            "url": "http://localhost:5191/",
            "title": "App",
            "signed_in": said,
            "tabs": [{"id": "t2", "login": "admin", "url": "u"}],
            "tab": "t2",
        }

    monkeypatch.setattr(renderer, "browse", browse)
    answer = browser_tool.browser(db, {"act": "open", "url": "localhost:5191", "login": "admin"})

    assert asked[0]["login"] == "admin"
    assert answer["signed_in"] == said


def test_a_login_and_a_private_tab_are_not_asked_for_together(shell_never_called, db: Path):
    answer = browser_tool.browser(db, {"act": "open", "url": "u", "login": "admin", "private": True})
    assert "not both" in answer["error"]


def test_a_tab_signed_in_as_a_login_says_so_in_the_tab_list(monkeypatch, db: Path):
    monkeypatch.setattr(
        renderer,
        "browse",
        lambda *a, **k: {
            "tab": "t2",
            "tabs": [
                {"id": "t1", "title": "A", "url": "a"},
                {"id": "t2", "title": "B", "url": "b", "login": "admin"},
            ],
        },
    )
    assert browser_tool.browser(db, {"act": "tabs"})["tabs"] == ["t1: A — a", "t2 (in front) as admin: B — b"]


# --------------------------------------------------------------------------- #
# Where each element is written
# --------------------------------------------------------------------------- #


def test_a_source_is_said_as_a_path_in_the_project(monkeypatch, tmp_path: Path):
    """The dev server says an absolute path, or the path the module was served at — relative to
    wherever the app's root is, which in a project with a `frontend/` folder is not the project."""
    page = tmp_path / "frontend" / "src" / "pages" / "Login.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("x")
    from kith.infra import workspace

    monkeypatch.setattr(workspace, "base_dir", lambda: tmp_path)

    listed = f'e4 textbox "Email" @{page}:12\ne7 button "Sign in" @/src/pages/Login.tsx:31\ne8 link "x" @/src/Gone.tsx:3'
    assert browser_tool._sourced(listed).splitlines() == [
        'e4 textbox "Email" @frontend/src/pages/Login.tsx:12',
        'e7 button "Sign in" @frontend/src/pages/Login.tsx:31',
        'e8 link "x" @/src/Gone.tsx:3',
    ]


# --------------------------------------------------------------------------- #
# An edit says what the page did with it
# --------------------------------------------------------------------------- #


@pytest.fixture
def project(never_the_real_workspace: Path) -> Path:
    (never_the_real_workspace / "src").mkdir(exist_ok=True)
    (never_the_real_workspace / "src" / "App.tsx").write_text("export const title = 'Old';\n")
    (never_the_real_workspace / "api.py").write_text("x = 1\n")
    return never_the_real_workspace


def edit(db: Path, path: Path, old: str, new: str) -> dict:
    return require("edit_files").run(db, {"edits": [{"path": str(path), "old": old, "new": new}]})


def test_an_edit_to_the_app_in_the_tab_says_what_the_page_did(monkeypatch, project: Path, db: Path):
    asked: list[tuple[str, dict]] = []

    def browse(act: str, owner: str = "", args: dict | None = None) -> dict:
        asked.append((act, args or {}))
        return {
            "reacted": "updated",
            "took": 340,
            "url": "http://localhost:5191/catalog?x=1",
            "errors": ["Uncaught TypeError: x is undefined (localhost:5191/src/App.tsx:3)"],
            "elements": 'changed since the last list (the rest still holds):\n+ e40 button "New"',
        }

    monkeypatch.setattr(renderer, "browse", browse)
    result = edit(db, project / "src" / "App.tsx", "Old", "New")

    assert "error" not in result, result
    page = result["page"]
    assert page.startswith(
        "The page in the browser (localhost:5191/catalog) hot-updated 0.3s after this edit."
    )
    assert "New errors: Uncaught TypeError" in page
    assert page.endswith('+ e40 button "New"')
    assert asked[0][0] == "after_edit" and isinstance(asked[0][1]["since"], int)


def test_an_edit_the_page_did_not_react_to_says_nothing(monkeypatch, project: Path, db: Path):
    monkeypatch.setattr(renderer, "browse", lambda *a, **k: {"reacted": ""})
    result = edit(db, project / "src" / "App.tsx", "Old", "New")
    assert "error" not in result and "page" not in result


def test_an_edit_to_a_backend_file_does_not_wait_on_the_page(shell_never_called, project: Path, db: Path):
    result = edit(db, project / "api.py", "1", "2")
    assert "error" not in result and "page" not in result
